"""ElevenLabs TTS: per-session voice/model, per-model text policy, disk cache, account options."""

import asyncio
import hashlib
import os
import time
from dataclasses import dataclass
from pathlib import Path

import aiohttp
from loguru import logger

import jp_text

SAMPLE_RATE = 24000
CACHE_DIR = Path(os.getenv("TTS_CACHE_DIR", Path(__file__).parent / ".tts-cache"))
API = "https://api.elevenlabs.io"

# Older models misread kanji (袋 -> ほくろ / タイ), so they get kana readings instead.
# v3/v4 read kanji correctly and sound more natural from it.
KANA_MODELS = {"eleven_flash_v2_5", "eleven_turbo_v2_5", "eleven_multilingual_v2"}

MODEL_NOTES = {
    "eleven_v4_turbo": "fast, natural (recommended)",
    "eleven_v4": "most expressive, slower to start",
    "eleven_v3": "expressive, slower to start",
    "eleven_v3_conversational": "expressive, conversational",
    "eleven_multilingual_v2": "smooth; reads kana",
    "eleven_turbo_v2_5": "fast; reads kana",
    "eleven_flash_v2_5": "fastest; reads kana, can sound flat",
}

PREVIEW_LINE = "いらっしゃいませ。{袋|ふくろ}はご{利用|りよう}ですか。"


@dataclass(frozen=True)
class Voice:
    """The TTS settings of one session."""

    voice: str
    model: str
    speed: float = 1.0


def default_voice() -> Voice:
    return Voice(
        voice=os.getenv("ELEVENLABS_VOICE_ID", "WQz3clzUdMqvBf0jswZQ"),
        model=os.getenv("ELEVENLABS_TTS_MODEL", "eleven_v4_turbo"),
        speed=float(os.getenv("TTS_SPEED", "1.0")),
    )


def text_for(markup: str, model: str) -> str:
    """What to send to the TTS for {漢字|かな} markup: kana for models that misread kanji."""
    if model in KANA_MODELS:
        return jp_text.markup_to_reading(markup)
    return jp_text.markup_to_plain(markup)


def _headers() -> dict:
    return {"xi-api-key": os.environ["ELEVENLABS_API_KEY"]}


async def synthesize(http: aiohttp.ClientSession, text: str, v: Voice) -> bytes:
    """One TTS request: raw 16-bit mono PCM at SAMPLE_RATE. Retries when the plan's
    concurrency limit is hit (429)."""
    url = f"{API}/v1/text-to-speech/{v.voice}?output_format=pcm_{SAMPLE_RATE}"
    body = {"text": text, "model_id": v.model, "language_code": "ja"}
    if v.speed != 1.0:
        body["voice_settings"] = {"speed": v.speed}
    for attempt in range(4):
        async with http.post(url, json=body, headers=_headers()) as r:
            if r.status == 200:
                return await r.read()
            detail = (await r.text())[:200]
        if r.status != 429 or attempt == 3:
            raise RuntimeError(f"ElevenLabs TTS {r.status}: {detail}")
        await asyncio.sleep(0.5 * 2**attempt)
    raise AssertionError("unreachable")


class TTSCache:
    """Disk cache of synthesized lines (PCM). Keyed by voice + model + speed + the exact
    text sent, so switching voice or model never plays stale audio. Fixed lines (script,
    replays, previews) are paid for once."""

    def __init__(self, http: aiohttp.ClientSession):
        self.http = http
        self.inflight: dict[str, asyncio.Future] = {}
        CACHE_DIR.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _key(text: str, v: Voice) -> str:
        raw = f"{v.voice}|{v.model}|{v.speed}|{SAMPLE_RATE}|{text}"
        return hashlib.sha256(raw.encode()).hexdigest()[:32]

    async def get(self, markup: str, v: Voice) -> bytes:
        text = text_for(markup, v.model)
        key = self._key(text, v)
        path = CACHE_DIR / f"{key}.pcm"
        if path.exists():
            logger.debug(f"TTS cache hit: {text}")
            return path.read_bytes()
        if key in self.inflight:  # already being fetched (e.g. by prefetch)
            return await asyncio.shield(self.inflight[key])
        fut = asyncio.get_running_loop().create_future()
        self.inflight[key] = fut
        try:
            audio = await self._synthesize(text, v)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(audio)
            tmp.rename(path)
            logger.info(f"TTS cache miss, synthesized ({v.model}): {text}")
            fut.set_result(audio)
            return audio
        except Exception as e:
            fut.set_exception(e)
            fut.exception()  # mark retrieved so an unawaited future doesn't warn
            raise
        finally:
            del self.inflight[key]

    async def _synthesize(self, text: str, v: Voice) -> bytes:
        return await synthesize(self.http, text, v)

    async def prefetch(self, markups: list[str], v: Voice):
        for markup in markups:  # one at a time: the plan limits concurrent requests
            try:
                await self.get(markup, v)
            except Exception as e:
                logger.warning(f"TTS prefetch failed for {markup}: {e}")


# --------------------------------------------------------------------------- options

_options: tuple[float, dict] | None = None
OPTIONS_TTL = 600


async def fetch_options(http: aiohttp.ClientSession) -> dict:
    """Japanese-capable TTS models and Japanese voices on the account (cached 10 min)."""
    global _options
    if _options and time.time() - _options[0] < OPTIONS_TTL:
        return _options[1]
    default = default_voice()

    async with http.get(f"{API}/v1/models", headers=_headers()) as r:
        r.raise_for_status()
        raw_models = await r.json()
    models = [
        {"id": m["model_id"], "name": m.get("name", m["model_id"]), "note": MODEL_NOTES.get(m["model_id"], "")}
        for m in raw_models
        if m.get("can_do_text_to_speech")
        and any(l.get("language_id") == "ja" for l in m.get("languages", []))
    ]
    order = list(MODEL_NOTES)
    models.sort(key=lambda m: order.index(m["id"]) if m["id"] in order else len(order))

    voices, token = [], None
    for _ in range(5):  # paginate, at most 500 voices
        params = {"page_size": "100", **({"next_page_token": token} if token else {})}
        async with http.get(f"{API}/v2/voices", headers=_headers(), params=params) as r:
            r.raise_for_status()
            page = await r.json()
        for v in page.get("voices", []):
            labels = v.get("labels") or {}
            verified = {l.get("language") for l in v.get("verified_languages") or []}
            native = labels.get("language") == "ja"
            if native or "ja" in verified or v["voice_id"] == default.voice:
                description = (v.get("name", "").split(" - ", 1) + [""])[1] or labels.get(
                    "descriptive", ""
                )
                voices.append(
                    {
                        "id": v["voice_id"],
                        "name": v.get("name", "").split(" - ")[0],
                        "description": description if native else f"multilingual · {description}",
                        "gender": labels.get("gender", ""),
                        "age": labels.get("age", ""),
                        "native": native,
                    }
                )
        token = page.get("next_page_token")
        if not page.get("has_more") or not token:
            break

    voices.sort(key=lambda v: not v["native"])  # native Japanese speakers first
    data = {"models": models, "voices": voices, "default": {"model": default.model, "voice": default.voice}}
    _options = (time.time(), data)
    return data


def resolve(voice_id: str | None, model_id: str | None) -> Voice:
    """The session's Voice from client choices; unknown/omitted values fall back to defaults."""
    d = default_voice()
    known = _options[1] if _options else None
    if known:
        if voice_id not in {v["id"] for v in known["voices"]}:
            voice_id = None
        if model_id not in {m["id"] for m in known["models"]}:
            model_id = None
    return Voice(voice=voice_id or d.voice, model=model_id or d.model, speed=d.speed)
