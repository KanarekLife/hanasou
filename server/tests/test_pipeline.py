"""Offline pipeline test: real PushToTalk / segmented STT base / Conductor / ReplyTap,
with the network calls (STT upload, LLM, translation) faked. No API keys needed.

Run: uv run python tests/test_pipeline.py
"""

import asyncio
import os
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("ELEVENLABS_API_KEY", "test")
os.environ.setdefault("DEEPSEEK_API_KEY", "test")

from pipecat.frames.frames import (  # noqa: E402
    SystemFrame,
    Frame,
    InputAudioRawFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TranscriptionFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor  # noqa: E402
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame  # noqa: E402
from pipecat.pipeline.pipeline import Pipeline  # noqa: E402
from pipecat.services.elevenlabs.stt import ElevenLabsSTTService  # noqa: E402
from pipecat.tests.utils import SleepFrame, run_test  # noqa: E402
from pipecat.utils.time import time_now_iso8601  # noqa: E402

import bot  # noqa: E402


@dataclass
class Cmd(SystemFrame):
    """Test-only frame: tells the Driver to call a client command."""

    cmd: str
    args: tuple = ()


class Driver(FrameProcessor):
    def __init__(self, ptt: bot.PushToTalk, conductor: bot.Conductor):
        super().__init__()
        self.ptt, self.conductor = ptt, conductor

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, Cmd):
            match frame.cmd:
                case "start":
                    self.conductor.enqueue(lambda: self.conductor.start(*frame.args))
                case "press":
                    self.conductor.enqueue(self.ptt.press)
                case "release":
                    self.conductor.enqueue(self.ptt.release)
                case "drill":
                    self.conductor.enqueue(lambda: self.conductor.drill_item(*frame.args))
                case "convo":
                    self.conductor.enqueue(lambda: self.conductor.start_lesson_convo(*frame.args))
            return
        await self.push_frame(frame, direction)


class FakeSTT(ElevenLabsSTTService):
    """Real SegmentedSTTService buffering; returns queued utterances instead of calling the API."""

    def __init__(self, utterances: list[str]):
        super().__init__(api_key="test", aiohttp_session=None)
        self.utterances = list(utterances)
        self.segment_sizes: list[int] = []

    async def run_stt(self, audio: bytes):
        self.segment_sizes.append(len(audio))
        yield TranscriptionFrame(self.utterances.pop(0), "", time_now_iso8601())


class FakeLLM(FrameProcessor):
    def __init__(self, replies: list[str]):
        super().__init__()
        self.replies = list(replies)
        self.contexts: list[list] = []

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            self.contexts.append(list(frame.context.get_messages()))
            reply = self.replies.pop(0)
            await self.push_frame(LLMFullResponseStartFrame())
            for chunk in (reply[: len(reply) // 2], reply[len(reply) // 2 :]):
                await self.push_frame(LLMTextFrame(chunk))
            await self.push_frame(LLMFullResponseEndFrame())
            return
        await self.push_frame(frame, direction)


def audio(secs=0.5):
    return InputAudioRawFrame(audio=b"\x01\x00" * int(16000 * secs), sample_rate=16000, num_channels=1)


def speak(text_secs=0.5):
    """Frames that simulate holding the talk key while speaking."""
    return [Cmd("press"), SleepFrame(0.05), audio(text_secs), audio(text_secs), SleepFrame(0.05),
            Cmd("release"), SleepFrame(0.3)]


def msgs(frames, type_=None):
    out = [f.data for f in frames if isinstance(f, RTVIServerMessageFrame)]
    return [m for m in out if type_ is None or m["type"] == type_]


async def test_stage1():
    ptt, conductor = bot.PushToTalk(), bot.Conductor()
    stt = FakeSTT(["すみません、これをください", "Yeah.", "はい、お会いします", "いいえ、大丈夫です"])
    judged = []

    async def fake_complete(system, user, json=False):
        judged.append(user.rsplit("Heard: ", 1)[-1])
        return (
            '{"verdict": "wrong", "coach": "You said お会いします (meet).", '
            '"correction": "いいえ、{大丈夫|だいじょうぶ}です。", "reaction": "えっ？{袋|ふくろ}は…？"}'
        )

    bot.complete = fake_complete
    names = {"name": "アレックス", "country": "アメリカ"}
    pipeline = Pipeline([Driver(ptt, conductor), ptt, stt, conductor])
    down, _ = await run_test(
        pipeline,
        frames_to_send=[audio(), Cmd("start", ("konbini", 1, names)), SleepFrame(0.1), *speak(), *speak(), *speak(), *speak()],
    )
    keyterms = stt._settings.keyterms
    spoken = [f.markup for f in down if isinstance(f, bot.SpeakCachedFrame)]
    verdicts = [(m["index"], m["verdict"]) for m in msgs(down, "assessment")]
    print("stage1 spoken:", spoken)
    print("stage1 assessments:", verdicts, "judged by LLM:", judged)
    assert len(stt.segment_sizes) == 4 and all(n > 16000 for n in stt.segment_sizes), stt.segment_sizes
    print("stage1 keyterms after last turn:", keyterms)
    assert keyterms == ["はい", "お願いします"], keyterms  # hints for the current learner line
    # exact matches skip the LLM; English ("Yeah.") is rejected without judging; only the wrong line was judged
    assert judged == ["はい、お会いします"], judged
    assert verdicts == [(1, "ok"), (3, "wrong"), (3, "wrong"), (3, "ok")], verdicts
    assert "English" in msgs(down, "assessment")[1]["coach"]
    assert spoken == [
        "いらっしゃいませ。",
        "{袋|ふくろ}はご{利用|りよう}ですか。",
        "えっ？{袋|ふくろ}は…？",  # partner reacts to the wrong line
        "お{弁当|べんとう}は{温|あたた}めますか。",
    ], spoken
    wrong = msgs(down, "assessment")[2]
    assert "<ruby>大丈夫<rt>だいじょうぶ</rt></ruby>" in wrong["correction_html"]
    assert not any(isinstance(f, TranscriptionFrame) for f in down)


async def test_stage2():
    ptt, conductor = bot.PushToTalk(), bot.Conductor()
    stt = FakeSTT(["これください"])
    llm = FakeLLM(["いらっしゃいませ。", "{袋|ふくろ}はご利用ですか。"])
    tap = bot.ReplyTap(conductor)

    async def fake_translate(text):
        return f"EN({text})"

    bot.translate = fake_translate

    async def fake_coach(system, user, json=False):
        return '{"verdict": "minor", "coach": "Add を.", "correction": "これをください。"}'

    bot.complete = fake_coach
    names = {"name": "アレックス", "country": "アメリカ"}
    pipeline = Pipeline([Driver(ptt, conductor), ptt, stt, conductor, llm, tap])
    down, _ = await run_test(
        pipeline,
        frames_to_send=[audio(), Cmd("start", ("konbini", 2, names)), SleepFrame(0.1), *speak()],
    )
    said = msgs(down, "partner_said")
    print("stage2 partner_said:", [(m["text"], m["html"]) for m in said])
    print("stage2 translations:", msgs(down, "translation"))
    assert [m["text"] for m in said] == ["いらっしゃいませ。", "袋はご利用ですか。"]
    assert "<ruby>袋<rt>ふくろ</rt></ruby>" in said[1]["html"]  # from the LLM's markup
    assert "<ruby>利用<rt>りよう</rt></ruby>" in said[1]["html"]  # auto furigana fallback
    assert llm.contexts[-1][2]["content"] == "いらっしゃいませ。"
    roles = [m["role"] for m in llm.contexts[-1]]
    assert roles == ["system", "user", "assistant", "user"], roles
    assert llm.contexts[-1][-1]["content"] == "これください"
    tips = msgs(down, "coach")
    assert tips and tips[0]["verdict"] == "minor" and tips[0]["id"] == msgs(down, "user_said")[0]["id"], tips
    assert len(msgs(down, "translation")) == 2


async def test_cache():
    """Cache: first get synthesizes, second is served from disk; key ignores nothing."""
    import tempfile

    import tts

    tts.CACHE_DIR = Path(tempfile.mkdtemp())
    v4 = tts.Voice("voice-a", "eleven_v4_turbo")
    flash = tts.Voice("voice-a", "eleven_flash_v2_5")
    calls = []

    class FakeCache(tts.TTSCache):
        async def _synthesize(self, text, v):
            calls.append((text, v.model))
            await asyncio.sleep(0.05)
            return b"\x00\x01" * 100

    cache = FakeCache(http=None)
    a, b = await asyncio.gather(cache.get("{袋|ふくろ}です。", v4), cache.get("{袋|ふくろ}です。", v4))
    c = await cache.get("{袋|ふくろ}です。", v4)
    assert a == b == c and calls == [("袋です。", "eleven_v4_turbo")], calls  # one synth, kanji for v4
    await cache.get("{袋|ふくろ}です。", flash)  # other model: separate entry, kana text
    assert calls[-1] == ("ふくろです。", "eleven_flash_v2_5"), calls
    await cache.get("{袋|ふくろ}です。", tts.Voice("voice-b", "eleven_v4_turbo"))  # other voice
    assert len(calls) == 3
    print("cache: ok, synth calls =", calls)


FIXTURE_LESSON = {
    "id": "lesson-01", "number": 1, "title": "State of being with だ and です", "part": "Part 1",
    "url": "https://yoku.bi/x", "register": "casual", "kind": "full", "focus": "だ/じゃない",
    "vocab": [{"ja": "{本|ほん}", "en": "book"}],
    "listen": [{"ja": "{本|ほん}じゃない。", "en": "It's not a book.", "question": "Is it a book?",
                "choices": ["Yes", "No"], "answer": 1}],
    "pairs": [{"a": {"ja": "{本|ほん}だ。", "en": "It's a book."},
               "b": {"ja": "{本|ほん}だった。", "en": "It was a book."}, "contrast": "past"}],
    "respond": [{"partner": "それ、{本|ほん}？", "cue": "Say no, it's not a book.",
                 "answers": ["ううん、{本|ほん}じゃない。"], "target": "じゃない"}],
    "convo": {"situation": "A friend asks about things on your desk.", "partner_role": "a friend",
              "partner_plan": "ask what things are", "opener": "ねえ、これ{何|なに}？", "target": "だ/じゃない"},
}


async def test_lessons():
    import tempfile, json as _json
    import lessons

    lessons.DIR = Path(tempfile.mkdtemp())
    (lessons.DIR / "lesson-01.json").write_text(_json.dumps(FIXTURE_LESSON, ensure_ascii=False))
    (lessons.DIR / "index.json").write_text(_json.dumps(
        [{"id": "lesson-01", "number": 1, "title": "x", "part": "Part 1", "url": "u", "available": True}]))
    lessons._load.cache_clear()
    got = lessons.get("lesson-01")
    assert got["respond"][0]["answers_html"][0] == "ううん、<ruby>本<rt>ほん</rt></ruby>じゃない。"
    assert "ねえ、これ" in got["convo"]["opener_html"] and "partner_plan" not in got["convo"]
    assert "ううん、{本|ほん}じゃない。" in lessons.known_texts("lesson-01")

    # drill: wrong (past instead of negative) is judged; exact answer skips the judge
    ptt, conductor = bot.PushToTalk(), bot.Conductor()
    stt = FakeSTT(["ううん、本だった", "ううん、本じゃない"])
    judged = []

    async def fake_complete(system, user, json=False):
        judged.append(user.rsplit("Heard: ", 1)[-1])
        return '{"verdict": "wrong", "coach": "That is past tense.", "correction": "ううん、{本|ほん}じゃない。"}'

    bot.complete = fake_complete
    voice = bot.tts.Voice("v", "eleven_v4_turbo")
    pipeline = Pipeline([Driver(ptt, conductor), ptt, stt, conductor])

    down, _ = await run_test(
        pipeline,
        frames_to_send=[audio(), Cmd("drill", ("lesson-01", 0, voice)), SleepFrame(0.1), *speak(), *speak()],
    )
    results = [(m["verdict"], m["index"]) for m in msgs(down, "drill_result")]
    spoken = [f.markup for f in down if isinstance(f, bot.SpeakCachedFrame)]
    print("drill results:", results, "judged:", judged, "spoken:", spoken, "keyterms:", stt._settings.keyterms)
    assert results == [("wrong", 0), ("ok", 0)], results
    assert judged == ["ううん、本だった"] and spoken == ["それ、{本|ほん}？"]
    assert stt._settings.keyterms == ["ううん", "本じゃない"], stt._settings.keyterms

    # lesson conversation: authored opener spoken from cache, LLM gets it as assistant turn
    ptt, conductor = bot.PushToTalk(), bot.Conductor()
    stt = FakeSTT(["それはペンだ"])
    llm = FakeLLM(["そうなんだ。"])
    tap = bot.ReplyTap(conductor)

    async def fake_any(system, user, json=False):
        return '{"verdict": "ok", "coach": "", "correction": ""}'

    bot.complete = fake_any
    pipeline = Pipeline([Driver(ptt, conductor), ptt, stt, conductor, llm, tap])
    down, _ = await run_test(
        pipeline,
        frames_to_send=[audio(), Cmd("convo", ("lesson-01", {"name": "スタン"}, voice)), SleepFrame(0.2), *speak()],
    )
    said = [m["text"] for m in msgs(down, "partner_said")]
    spoken = [f.markup for f in down if isinstance(f, bot.SpeakCachedFrame)]
    print("convo partner_said:", said, "spoken from cache:", spoken)
    assert said == ["ねえ、これ何？", "そうなんだ。"], said
    assert spoken == ["ねえ、これ{何|なに}？"]
    ctx = llm.contexts[-1]
    assert [m["role"] for m in ctx] == ["system", "user", "assistant", "user"], ctx
    assert "casual plain form" in ctx[0]["content"] and "Lesson 1" in ctx[0]["content"]


async def main():
    await test_lessons()
    await test_cache()
    await test_stage1()
    await test_stage2()
    print("ALL OK")


asyncio.run(main())
