"""Pipecat voice pipeline: hold-to-talk STT -> (script | LLM) -> TTS.

Pipeline:
    transport.input -> PushToTalk -> ElevenLabs STT -> Conductor -> LLM -> ReplyTap -> ElevenLabs TTS -> transport.output

* PushToTalk turns the client's "ptt" messages into VAD start/stop frames, so the
  segmented ElevenLabs STT transcribes exactly what was said while the key was held.
* Conductor owns the lesson: in stage 1 it plays the partner's scripted lines and
  scores the learner's lines; in stages 2/3 it drives an LLM role-play.
* ReplyTap collects each LLM reply and sends it to the client with furigana + translation.
"""

import asyncio
import re
import os
from collections.abc import Awaitable, Callable

import aiohttp
from dataclasses import dataclass, field

from loguru import logger
from openai import AsyncOpenAI

from pipecat.frames.frames import (
    DataFrame,
    Frame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    TTSUpdateSettingsFrame,
    STTUpdateSettingsFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame
from pipecat.services.deepseek.llm import DeepSeekLLMService
from pipecat.services.elevenlabs.stt import ElevenLabsSTTService
from pipecat.services.elevenlabs.tts import ElevenLabsHttpTTSService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transcriptions.language import Language
from fastapi import WebSocket
from pipecat.serializers.protobuf import ProtobufFrameSerializer
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
from pipecat.workers.runner import WorkerRunner

import coach
import jp_text
import lessons
import tts
from scenarios import Scenario, get_scenario



# --------------------------------------------------------------------------- LLM config


def llm_config() -> tuple[str, str | None, str]:
    """(api_key, base_url, model) for the role-play LLM. Any OpenAI-compatible API works."""
    if os.getenv("LLM_BASE_URL"):
        return (
            os.environ["LLM_API_KEY"],
            os.environ["LLM_BASE_URL"],
            os.getenv("LLM_MODEL", "gpt-4.1-mini"),
        )
    return (
        os.environ["DEEPSEEK_API_KEY"],
        "https://api.deepseek.com/v1",
        os.getenv("LLM_MODEL", "deepseek-flash"),
    )


def make_llm_service():
    api_key, base_url, model = llm_config()
    if "deepseek.com" in (base_url or ""):
        return DeepSeekLLMService(
            api_key=api_key,
            settings=DeepSeekLLMService.Settings(
                model=model, temperature=0.7, thinking={"type": "disabled"}
            ),
        )
    return OpenAILLMService(
        api_key=api_key,
        base_url=base_url,
        settings=OpenAILLMService.Settings(model=model, temperature=0.7),
    )


_text_client: AsyncOpenAI | None = None


async def complete(system: str, user: str, *, json: bool = False) -> str:
    """One-shot LLM call (translations, feedback) outside the voice pipeline."""
    global _text_client
    api_key, base_url, model = llm_config()
    if _text_client is None:
        _text_client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    resp = await _text_client.chat.completions.create(
        model=model,
        temperature=0.2,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        **({"response_format": {"type": "json_object"}} if json else {}),
        # DeepSeek V4 thinks before answering unless told not to; we want fast replies.
        **({"extra_body": {"thinking": {"type": "disabled"}}} if "deepseek.com" in (base_url or "") else {}),
    )
    return (resp.choices[0].message.content or "").strip()


async def translate(ja: str) -> str:
    return await complete(
        "Translate the Japanese line into natural, concise English. Output only the translation.",
        ja,
    )


# --------------------------------------------------------------------------- STT hints

_JAPANESE_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")


def has_japanese(text: str) -> bool:
    return bool(_JAPANESE_RE.search(text))


def keyterms_for(lines: list[dict]) -> list[str]:
    """Phrases from script lines, to bias Scribe toward what the learner will likely say
    (short replies like いいえ otherwise come back as English "yeah")."""
    terms: list[str] = []
    for line in lines:
        for phrase in re.split(r"[、。？！?!\s]+", line["plain"]):
            if phrase and len(phrase) <= 40 and phrase not in terms:
                terms.append(phrase)
    return terms[:50]


# --------------------------------------------------------------------------- cached speech


@dataclass
class SpeakCachedFrame(DataFrame):
    """Speak a fixed line through the cache instead of the streaming TTS."""

    markup: str
    voice: tts.Voice


class CachedSpeech(FrameProcessor):
    """Sits after the streaming TTS (which passes SpeakCachedFrame through untouched)
    and turns SpeakCachedFrame into audio from the cache."""

    def __init__(self, cache: tts.TTSCache):
        super().__init__()
        self.cache = cache

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, SpeakCachedFrame):
            try:
                audio = await self.cache.get(frame.markup, frame.voice)
            except Exception as e:
                logger.error(f"cached TTS failed: {e}")
                return
            await self.push_frame(
                TTSAudioRawFrame(audio=audio, sample_rate=tts.SAMPLE_RATE, num_channels=1)
            )
            return
        await self.push_frame(frame, direction)


# --------------------------------------------------------------------------- processors


class PushToTalk(FrameProcessor):
    """Converts hold-to-talk events from the client into VAD frames for the segmented STT."""

    def __init__(self):
        super().__init__()
        self.held = False

    async def press(self):
        if self.held:
            return
        self.held = True
        await self.broadcast_interruption()  # stop the partner if they're still talking
        await self.push_frame(VADUserStartedSpeakingFrame())

    async def release(self):
        if not self.held:
            return
        self.held = False
        await self.push_frame(VADUserStoppedSpeakingFrame())

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)


@dataclass
class Session:
    scenario: Scenario
    stage: int  # 1 = script, 2 = subtitles only, 3 = nothing
    names: dict[str, str]
    index: int = 0  # stage 1: position in the script
    context: LLMContext = field(default_factory=LLMContext)
    transcript: list[dict] = field(default_factory=list)
    last_partner_markup: str = ""
    voice: tts.Voice = field(default_factory=tts.default_voice)


class Conductor(FrameProcessor):
    """Runs the lesson. Receives user transcriptions, emits TTS text or LLM context."""

    def __init__(self, cache: "tts.TTSCache | None" = None):
        super().__init__()
        self.cache = cache
        self.session: Session | None = None
        self.drill: dict | None = None  # grammar-lesson Respond step: {lesson, index, item, register, voice}
        self._utterance_id = 0
        self._commands: asyncio.Queue[Callable[[], Awaitable[None]]] = asyncio.Queue()
        self._command_task: asyncio.Task | None = None

    def enqueue(self, command: Callable[[], Awaitable[None]]):
        """Run client commands one at a time, in order, in their own task.

        Commands broadcast interruptions, and an interruption cancels the task that is
        processing frames, so commands must not run inside a processor's frame task.
        """
        if self._command_task is None:
            self._command_task = self.create_task(self._run_commands())
        self._commands.put_nowait(command)

    async def cleanup(self):
        await super().cleanup()
        if self._command_task:
            await self.cancel_task(self._command_task)
            self._command_task = None

    async def _run_commands(self):
        while True:
            command = await self._commands.get()
            try:
                await command()
            except Exception as e:
                logger.exception(f"client command failed: {e}")

    # ---- helpers

    async def _hint_stt(self, lines: list[dict]):
        """Send keyterms upstream to the STT (it sits before the conductor)."""
        terms = keyterms_for(lines)
        if terms != getattr(self, "_keyterms", None):
            self._keyterms = terms
            await self.push_frame(
                STTUpdateSettingsFrame(delta=ElevenLabsSTTService.Settings(keyterms=terms)),
                FrameDirection.UPSTREAM,
            )

    async def send(self, msg: dict):
        await self.push_frame(RTVIServerMessageFrame(data=msg))

    def _line(self, i: int):
        return self.session.scenario.lines(self.session.names)[i]

    # ---- client commands

    async def start(
        self, scenario_id: str, stage: int, names: dict[str, str], voice: tts.Voice | None = None
    ):
        await self._begin(get_scenario(scenario_id), stage, names, voice)

    async def start_lesson_convo(self, lesson_id: str, names: dict[str, str], voice: tts.Voice):
        """Grammar lesson step 4: a short free conversation, run like a stage-2 scenario."""
        await self._begin(lessons.LessonConversation(lesson_id), 2, names, voice)

    async def _begin(self, scenario, stage: int, names: dict[str, str], voice: tts.Voice | None):
        await self.broadcast_interruption()
        self.drill = None
        voice = voice or tts.default_voice()
        self.session = Session(scenario=scenario, stage=stage, names=names, voice=voice)
        # Streamed replies (stages 2-3) use the session's voice and model too.
        await self.push_frame(
            TTSUpdateSettingsFrame(
                delta=ElevenLabsHttpTTSService.Settings(voice=voice.voice, model=voice.model)
            )
        )
        await self.send({"type": "session_started", "scenario": scenario.id, "stage": stage})
        if stage == 1:
            if self.cache:  # warm the cache so every partner line plays instantly
                partner = [l["markup"] for l in scenario.lines(names) if l["speaker"] == "partner"]
                self.create_task(self.cache.prefetch(partner[1:], voice))
            await self._advance_script()
        else:
            await self._hint_stt(
                [l for l in scenario.lines(names) if l["speaker"] == "you"]
            )
            self.session.context.set_messages(
                [{"role": "system", "content": scenario.system_prompt(stage, names)}]
            )
            opener = getattr(scenario, "opener", None)
            if opener:  # authored first line: speak it from the cache, no LLM call
                s = self.session
                s.context.add_message({"role": "user", "content": "（会話を始めてください。）"})
                s.context.add_message({"role": "assistant", "content": opener})
                s.transcript.append({"role": "partner", "text": jp_text.markup_to_plain(opener)})
                s.last_partner_markup = opener
                await self.send(
                    {"type": "partner_said", "id": 0, "text": jp_text.markup_to_plain(opener),
                     "html": jp_text.markup_or_auto_ruby_html(opener), "interrupted": False}
                )
                await self.push_frame(SpeakCachedFrame(opener, voice))
                self.create_task(self._send_translation(0, jp_text.markup_to_plain(opener)))
                await self.send({"type": "your_turn"})
            elif scenario.partner_speaks_first:
                self.session.context.add_message(
                    {"role": "user", "content": "（会話を始めてください。）"}
                )
                await self.push_frame(LLMContextFrame(context=self.session.context))
            else:
                await self.send({"type": "your_turn"})

    async def _send_translation(self, msg_id, text: str):
        try:
            await self.send({"type": "translation", "id": msg_id, "en": await translate(text)})
        except Exception as e:
            logger.warning(f"translation failed: {e}")

    async def drill_item(self, lesson_id: str, index: int, voice: tts.Voice):
        """Grammar lesson step 3: the partner gives one prompt; the next utterance is judged."""
        await self.broadcast_interruption()
        self.session = None
        item = lessons.respond_item(lesson_id, index)
        register = lessons._raw(lesson_id)["register"]
        self.drill = {"lesson": lesson_id, "index": index, "item": item, "register": register, "voice": voice}
        await self._hint_stt(
            [{"plain": jp_text.markup_to_plain(a)} for a in item.get("answers", [])]
        )
        await self.send({"type": "drill_ready", "lesson": lesson_id, "index": index})
        if item.get("partner"):
            self.drill["last_partner_markup"] = item["partner"]
            await self.push_frame(SpeakCachedFrame(item["partner"], voice))
        await self.send({"type": "your_turn"})

    async def _judge_drill(self, said: str, utt_id: int):
        d = self.drill
        result = await coach.judge_drill(complete, item=d["item"], register=d["register"], heard=said)
        if self.drill is not d:  # moved on meanwhile
            return
        msg = result.to_message()
        msg.pop("reaction_html", None)
        await self.send({"type": "drill_result", "lesson": d["lesson"], "index": d["index"], "id": utt_id, **msg})
        if result.verdict == "wrong":  # accepted answers end the item: the client moves on
            await self.send({"type": "your_turn", "retry": True})

    async def skip(self):
        """Stage 1: give up on the current line and move on."""
        s = self.session
        if s and s.stage == 1 and s.index < len(s.scenario.raw_lines):
            s.index += 1
            await self._advance_script()

    async def replay(self):
        """Repeat the partner's most recent line."""
        if self.drill and self.drill.get("last_partner_markup"):
            await self.broadcast_interruption()
            await self.push_frame(SpeakCachedFrame(self.drill["last_partner_markup"], self.drill["voice"]))
            return
        s = self.session
        if not s:
            return
        if s.last_partner_markup:
            await self.broadcast_interruption()
            await self.push_frame(SpeakCachedFrame(s.last_partner_markup, s.voice))

    async def stop(self):
        await self.broadcast_interruption()
        self.drill = None
        if self.session:
            await self.send({"type": "session_ended", "transcript": self.session.transcript})
        self.session = None

    # ---- stage 1: scripted

    async def _advance_script(self):
        s = self.session
        lines = s.scenario.lines(s.names)
        if s.index >= len(lines):
            await self.send({"type": "session_ended", "transcript": s.transcript})
            return
        line = lines[s.index]
        if line["speaker"] == "partner":
            s.transcript.append({"role": "partner", "text": line["plain"]})
            s.last_partner_markup = line["markup"]
            await self.send({"type": "script_position", "index": s.index})
            await self.push_frame(SpeakCachedFrame(line["markup"], s.voice))
            s.index += 1
            await self._advance_script()  # next is (normally) the learner's line
        else:
            await self._hint_stt([line])
            await self.send({"type": "script_position", "index": s.index})
            await self.send({"type": "your_turn"})

    async def _judge_script_line(self, said: str, utt_id: int):
        """Stage 1: judge meaning, then continue the script or let the partner react."""
        s = self.session
        index = s.index
        result = await coach.judge_script_line(
            complete,
            scene=s.scenario.title,
            partner_role=s.scenario.partner_role,
            script=s.scenario.lines(s.names),
            index=index,
            transcript=s.transcript,
            heard=said,
        )
        if self.session is not s or s.index != index:  # restarted or skipped meanwhile
            return
        await self.send({"type": "assessment", "index": index, "id": utt_id, **result.to_message()})
        s.transcript.append({"role": "you", "text": said})
        if result.verdict in ("ok", "minor"):
            s.index += 1
            await self._advance_script()
            return
        if result.reaction:  # partner reacts to what it actually heard, then you retry
            s.transcript.append({"role": "partner", "text": jp_text.markup_to_plain(result.reaction)})
            s.last_partner_markup = result.reaction
            await self.push_frame(SpeakCachedFrame(result.reaction, s.voice))
        await self.send({"type": "your_turn", "retry": True})

    async def _didnt_catch(self, said: str, utt_id: int):
        if self.drill:
            d = self.drill
            await self.send(
                {"type": "drill_result", "lesson": d["lesson"], "index": d["index"], "id": utt_id,
                 "verdict": "wrong", "correction_html": "",
                 "coach": f"I heard English (\u201c{said}\u201d), which probably means the recognizer "
                          "misheard you. Try again in Japanese, a little slower and clearer."}
            )
            await self.send({"type": "your_turn", "retry": True})
            return
        s = self.session
        tip = (
            f"I heard English (\u201c{said}\u201d), which probably means the recognizer "
            "misheard you. Try again in Japanese, a little slower and clearer."
        )
        if s.stage == 1:
            line = self._line(s.index)
            await self.send(
                {"type": "assessment", "index": s.index, "id": utt_id, "verdict": "wrong",
                 "coach": tip, "correction_html": line["html"], "reaction_html": ""}
            )
        else:
            await self.send(
                {"type": "coach", "id": utt_id, "verdict": "wrong", "coach": tip, "correction_html": ""}
            )
        await self.send({"type": "your_turn", "retry": True})

    async def _coach_free_line(self, s: "Session", said: str, utt_id: int, transcript: list[dict]):
        """Stage 2: a coaching tip under the learner's bubble (runs alongside the reply)."""
        result = await coach.coach_free_line(
            complete, scene=s.scenario.title, goal=s.scenario.goal, transcript=transcript, heard=said
        )
        if result and self.session is s:
            msg = result.to_message()
            msg.pop("reaction_html", None)
            await self.send({"type": "coach", "id": utt_id, **msg})

    # ---- frames

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, TranscriptionFrame):
            said = frame.text.strip()
            if not said or not (self.session or self.drill):
                return
            self._utterance_id += 1
            utt_id = self._utterance_id
            await self.send(
                {"type": "user_said", "id": utt_id, "text": said, "html": jp_text.auto_ruby_html(said)}
            )
            if not has_japanese(said):
                # No Japanese at all: almost surely a misrecognition (いいえ -> "Yeah").
                # Don't judge it or pass it to the partner; ask the learner to repeat.
                await self._didnt_catch(said, utt_id)
                return
            if self.drill:
                await self._judge_drill(said, utt_id)
            elif self.session.stage == 1:
                await self._judge_script_line(said, utt_id)
            else:
                if self.session.stage == 2:
                    transcript = [*self.session.transcript, {"role": "you", "text": said}]
                    self.create_task(self._coach_free_line(self.session, said, utt_id, transcript))
                self.session.transcript.append({"role": "you", "text": said})
                self.session.context.add_message({"role": "user", "content": said})
                await self.push_frame(LLMContextFrame(context=self.session.context))
            return

        await self.push_frame(frame, direction)


class ReplyTap(FrameProcessor):
    """Sits after the LLM: records each reply in the context and sends it to the client."""

    def __init__(self, conductor: Conductor):
        super().__init__()
        self.conductor = conductor
        self.buf: list[str] | None = None
        self.counter = 0

    async def _commit(self, interrupted: bool):
        markup = "".join(self.buf or []).strip()
        self.buf = None
        s = self.conductor.session
        if not markup or not s:
            return
        text = jp_text.markup_to_plain(markup)
        s.context.add_message({"role": "assistant", "content": markup})
        s.transcript.append({"role": "partner", "text": text})
        s.last_partner_markup = markup
        self.counter += 1
        msg_id = self.counter
        await self.push_frame(
            RTVIServerMessageFrame(
                data={
                    "type": "partner_said",
                    "id": msg_id,
                    "text": text,
                    "html": jp_text.markup_or_auto_ruby_html(markup),
                    "interrupted": interrupted,
                }
            )
        )
        if s.stage == 2:
            self.create_task(self._send_translation(msg_id, text))
        await self.push_frame(RTVIServerMessageFrame(data={"type": "your_turn"}))

    async def _send_translation(self, msg_id: int, text: str):
        try:
            en = await translate(text)
            await self.push_frame(
                RTVIServerMessageFrame(data={"type": "translation", "id": msg_id, "en": en})
            )
        except Exception as e:
            logger.warning(f"translation failed: {e}")

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMFullResponseStartFrame):
            self.buf = []
        elif isinstance(frame, LLMTextFrame) and self.buf is not None:
            self.buf.append(frame.text)
        elif isinstance(frame, LLMFullResponseEndFrame):
            await self._commit(interrupted=False)
        elif isinstance(frame, InterruptionFrame) and self.buf:
            await self._commit(interrupted=True)
        await self.push_frame(frame, direction)


# --------------------------------------------------------------------------- bot


async def run_bot(websocket: WebSocket):
    async with aiohttp.ClientSession() as http:
        await _run_bot(websocket, http)


async def _run_bot(websocket: WebSocket, http: aiohttp.ClientSession):
    # Audio and RTVI messages over one WebSocket (protobuf frames): it goes through any HTTPS
    # gateway, unlike WebRTC's UDP media.
    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            serializer=ProtobufFrameSerializer(),
        ),
    )

    stt = ElevenLabsSTTService(
        api_key=os.environ["ELEVENLABS_API_KEY"],
        aiohttp_session=http,
        settings=ElevenLabsSTTService.Settings(language=Language.JA),
    )
    conductor = Conductor(tts.TTSCache(http))
    default = tts.default_voice()

    async def speak_text(text: str, text_type) -> str:
        """Strip {漢字|かな} markup before TTS (kana for models that misread kanji)."""
        s = conductor.session
        return tts.text_for(text, s.voice.model if s else default.model)

    # Eleven v3/v4 models aren't served over the WebSocket endpoint, so stream over HTTP.
    tts_service = ElevenLabsHttpTTSService(
        api_key=os.environ["ELEVENLABS_API_KEY"],
        aiohttp_session=http,
        settings=ElevenLabsHttpTTSService.Settings(
            voice=default.voice,
            model=default.model,
            language=Language.JA,
            speed=default.speed if default.speed != 1.0 else None,
        ),
        text_transforms=[("*", speak_text)],
    )
    llm = make_llm_service()

    ptt = PushToTalk()
    tap = ReplyTap(conductor)
    cached_speech = CachedSpeech(conductor.cache)

    pipeline = Pipeline(
        [transport.input(), ptt, stt, conductor, llm, tap, tts_service, cached_speech, transport.output()]
    )
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=tts.SAMPLE_RATE),
        idle_timeout_secs=None,
    )

    @worker.rtvi.event_handler("on_client_message")
    async def on_client_message(rtvi, message):
        data = message.data or {}
        logger.debug(f"client message: {message.type} {data}")
        match message.type:
            case "ptt":
                conductor.enqueue(ptt.press if data.get("down") else ptt.release)
            case "start":
                names = {
                    "name": data.get("name") or "アレックス",
                    "country": data.get("country") or "アメリカ",
                }
                voice = tts.resolve(data.get("voice"), data.get("model"))
                conductor.enqueue(
                    lambda: conductor.start(data["scenario"], int(data.get("stage", 1)), names, voice)
                )
            case "drill_item":
                voice = tts.resolve(data.get("voice"), data.get("model"))
                conductor.enqueue(
                    lambda: conductor.drill_item(data["lesson"], int(data["index"]), voice)
                )
            case "convo_start":
                voice = tts.resolve(data.get("voice"), data.get("model"))
                names = {"name": data.get("name") or "アレックス", "country": data.get("country") or ""}
                conductor.enqueue(lambda: conductor.start_lesson_convo(data["lesson"], names, voice))
            case "skip":
                conductor.enqueue(conductor.skip)
            case "replay":
                conductor.enqueue(conductor.replay)
            case "stop":
                conductor.enqueue(conductor.stop)

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await worker.cancel()

    runner = WorkerRunner(handle_sigint=False)
    await runner.run(worker)
