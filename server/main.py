"""HTTP server: login, the voice WebSocket for the Pipecat bot, lessons, scenarios, per-user state,
feedback and the static web app."""

import json
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")
load_dotenv()

import os  # noqa: E402

import uvicorn  # noqa: E402
import aiohttp  # noqa: E402
from fastapi import Body, FastAPI, HTTPException, Request, Response, WebSocket  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from loguru import logger  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from starlette.middleware.sessions import SessionMiddleware  # noqa: E402

import auth  # noqa: E402
import jp_text  # noqa: E402
import store  # noqa: E402
import lessons  # noqa: E402
import tts  # noqa: E402
from bot import complete, run_bot  # noqa: E402
from scenarios import all_scenarios, get_scenario  # noqa: E402

app = FastAPI()
app.include_router(auth.router)
# Starlette runs the last-added middleware first: session -> websocket guard -> login check.
app.add_middleware(auth.RequireLogin)
app.add_middleware(auth.WebSocketGuard)
app.add_middleware(
    SessionMiddleware,
    secret_key=auth.session_secret(),
    session_cookie="hanasou_session",
    max_age=60 * 60 * 24 * 30,
    same_site="lax",
    https_only=auth.ENABLED,
)
_http: aiohttp.ClientSession | None = None


def http() -> aiohttp.ClientSession:
    global _http
    if _http is None or _http.closed:
        _http = aiohttp.ClientSession()
    return _http


@app.get("/api/tts-options")
async def tts_options():
    """Japanese voices and TTS models available on the ElevenLabs account."""
    try:
        return await tts.fetch_options(http())
    except Exception as e:
        logger.warning(f"tts options failed: {e}")
        d = tts.default_voice()
        return {"models": [], "voices": [], "default": {"model": d.model, "voice": d.voice}}


@app.get("/api/tts-preview")
async def tts_preview(voice: str | None = None, model: str | None = None):
    """A short sample line in the chosen voice/model, as WAV (cached, so replays are free)."""
    await tts.fetch_options(http())  # so resolve() can validate the ids
    v = tts.resolve(voice, model)
    pcm = await tts.TTSCache(http()).get(tts.PREVIEW_LINE, v)
    return Response(content=_wav(pcm, tts.SAMPLE_RATE), media_type="audio/wav")


def _wav(pcm: bytes, rate: int) -> bytes:
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


@app.get("/api/lessons")
async def lesson_index():
    return lessons.index()


@app.get("/api/lessons/{lesson_id}")
async def lesson(lesson_id: str):
    try:
        return lessons.get(lesson_id)
    except KeyError:
        raise HTTPException(404, "unknown lesson")


_say_allowed: tuple[int, set[str]] | None = None


def _known_lines() -> set[str]:
    global _say_allowed
    v = lessons.version()
    if _say_allowed is None or _say_allowed[0] != v:
        allowed = set()
        for e in lessons.index()["lessons"]:
            if e.get("available"):
                allowed |= lessons.known_texts(e["id"])
        _say_allowed = (v, allowed)
    return _say_allowed[1]


@app.get("/api/say")
async def say(text: str, voice: str | None = None, model: str | None = None):
    """A lesson line in the chosen partner voice, as WAV. Only lines that exist in the lesson
    content are synthesized (so this can't be used to spend TTS credits on arbitrary text);
    everything is cached, so replays are free."""
    if text not in _known_lines():
        raise HTTPException(404, "unknown line")
    await tts.fetch_options(http())
    pcm = await tts.TTSCache(http()).get(text, tts.resolve(voice, model))
    return Response(content=_wav(pcm, tts.SAMPLE_RATE), media_type="audio/wav")


@app.get("/api/scenarios")
async def scenarios(name: str = "アレックス", country: str = "アメリカ"):
    names = {"name": name, "country": country}
    return [s.summary(names) for s in all_scenarios()]


@app.websocket("/api/ws")
async def voice(websocket: WebSocket):
    """One voice session (audio + RTVI messages). Login is checked by auth.WebSocketGuard."""
    await websocket.accept()
    await run_bot(websocket)


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.get("/api/me")
async def me(request: Request):
    return {**auth.current_user(request), "auth": auth.ENABLED}


@app.get("/api/state")
async def get_state(request: Request):
    return store.load(auth.current_user(request)["id"])


@app.put("/api/state")
async def put_state(request: Request, values: dict = Body(...)):
    try:
        store.save(auth.current_user(request)["id"], values)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


class FeedbackRequest(BaseModel):
    scenario: str
    transcript: list[dict]


FEEDBACK_PROMPT = """You are a kind, precise Japanese teacher reviewing a beginner's spoken role-play.
The learner's lines come from speech recognition, so ignore obvious recognition noise and
kanji-vs-kana differences; focus on grammar, word choice, politeness and naturalness.

Return JSON: {"overall": "<2-3 encouraging sentences in English>",
"items": [{"said": "<learner line>", "better": "<corrected or more natural Japanese, or same if fine>",
"note": "<short English explanation, empty if fine>"}]}
Include one item per learner line, in order."""


@app.post("/api/feedback")
async def feedback(req: FeedbackRequest):
    try:
        scenario = get_scenario(req.scenario)
    except KeyError:
        raise HTTPException(404, "unknown scenario")
    convo = "\n".join(
        f"{'LEARNER' if t['role'] == 'you' else 'PARTNER'}: {t['text']}" for t in req.transcript
    )
    raw = await complete(
        FEEDBACK_PROMPT,
        f"Scene: {scenario.title}\nGoal: {scenario.goal}\n\nConversation:\n{convo}",
        json=True,
    )
    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning(f"feedback was not JSON: {raw[:200]}")
        return {"overall": raw, "items": []}
    for item in result.get("items", []):
        item["better_html"] = jp_text.auto_ruby_html(item.get("better", ""))
    return result


dist = Path(__file__).parent.parent / "web" / "dist"
if dist.exists():
    app.mount("/", StaticFiles(directory=dist, html=True), name="web")


if __name__ == "__main__":
    uvicorn.run(
        app,
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "7860")),
        proxy_headers=True,
        forwarded_allow_ips=os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1"),
    )
