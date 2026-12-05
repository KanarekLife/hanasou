"""Grammar-lesson practice content (generated from the Yokubi guide, https://yoku.bi, CC BY 4.0).

Content lives in server/lessons/<id>.json (see content/generate_lessons.py). This module loads
it, adds rendered furigana HTML for the client, and adapts a lesson's mini-conversation to the
Scenario interface the voice pipeline already uses.
"""

import json
from functools import cache
from pathlib import Path

import jp_text
from scenarios import partner_rules

DIR = Path(__file__).with_name("lessons")
CREDIT = {"name": "Yokubi", "url": "https://yoku.bi", "license": "CC BY 4.0"}


def _render(markup: str) -> str:
    return jp_text.markup_or_auto_ruby_html(markup or "")


def _raw(lesson_id: str) -> dict:
    path = DIR / f"{lesson_id}.json"
    if not path.resolve().is_relative_to(DIR.resolve()) or not path.exists():
        raise KeyError(lesson_id)
    return _load(path, path.stat().st_mtime_ns)  # re-read when the file is regenerated


@cache
def _load(path: Path, mtime: int) -> dict:
    return json.loads(path.read_text())


def version() -> int:
    """Changes whenever lesson content is (re)generated."""
    return max((p.stat().st_mtime_ns for p in DIR.glob("*.json")), default=0)


def index() -> dict:
    entries = json.loads((DIR / "index.json").read_text()) if (DIR / "index.json").exists() else []
    out = []
    for e in entries:
        item = dict(e)
        # Availability is whatever is on disk now (lessons can be regenerated while running).
        item["available"] = (DIR / f"{e['id']}.json").exists()
        if item["available"]:
            raw = _raw(e["id"])
            item.update(register=raw["register"], kind=raw["kind"], focus=raw.get("focus", ""))
        out.append(item)
    return {"credit": CREDIT, "lessons": out}


def get(lesson_id: str) -> dict:
    """The lesson for the client: every markup field gets a rendered *_html sibling."""
    raw = _raw(lesson_id)
    lesson = {k: v for k, v in raw.items() if not k.startswith("_")}
    lesson["vocab"] = [{**v, "html": _render(v["ja"])} for v in raw.get("vocab", [])]
    lesson["listen"] = [{**it, "html": _render(it["ja"])} for it in raw.get("listen", [])]
    lesson["pairs"] = [
        {**p, "a": {**p["a"], "html": _render(p["a"]["ja"])}, "b": {**p["b"], "html": _render(p["b"]["ja"])}}
        for p in raw.get("pairs", [])
    ]
    lesson["respond"] = [
        {
            **it,
            "partner": it.get("partner") or "",
            "partner_html": _render(it.get("partner") or ""),
            "answers_html": [_render(a) for a in it.get("answers", [])],
        }
        for it in raw.get("respond", [])
    ]
    convo = raw.get("convo")
    lesson["convo"] = (
        {k: convo[k] for k in ("situation", "partner_role", "opener", "target")}
        | {"opener_html": _render(convo["opener"])}
        if convo
        else None
    )
    return lesson


def respond_item(lesson_id: str, index: int) -> dict:
    return _raw(lesson_id)["respond"][index]


def known_texts(lesson_id: str) -> set[str]:
    """Every Japanese line in a lesson (the only texts /api/say will synthesize)."""
    raw = _raw(lesson_id)
    texts = {v["ja"] for v in raw.get("vocab", [])}
    texts |= {it["ja"] for it in raw.get("listen", [])}
    for p in raw.get("pairs", []):
        texts |= {p["a"]["ja"], p["b"]["ja"]}
    for it in raw.get("respond", []):
        texts |= {it.get("partner") or ""} | set(it.get("answers", []))
    if raw.get("convo"):
        texts.add(raw["convo"]["opener"])
    return texts - {""}


class LessonConversation:
    """A lesson's mini-conversation, shaped like a Scenario for the Conductor."""

    partner_speaks_first = True

    def __init__(self, lesson_id: str):
        raw = _raw(lesson_id)
        if not raw.get("convo"):
            raise KeyError(f"{lesson_id} has no conversation")
        self.raw = raw
        self.id = lesson_id
        self.convo = raw["convo"]
        self.title = f"Lesson {raw['number']}: {raw['title']}"
        self.goal = self.convo["situation"]
        self.partner_role = self.convo["partner_role"]
        self.opener = self.convo["opener"]
        # Expected learner phrases, used as speech-recognition hints.
        self.raw_lines = [
            {"speaker": "you", "ja": a} for it in raw.get("respond", []) for a in it.get("answers", [])
        ]

    def lines(self, names: dict[str, str]) -> list[dict]:
        return [
            {"index": i, "speaker": l["speaker"], "markup": l["ja"], "plain": jp_text.markup_to_plain(l["ja"]),
             "html": _render(l["ja"]), "en": ""}
            for i, l in enumerate(self.raw_lines)
        ]

    def system_prompt(self, stage: int, names: dict[str, str]) -> str:
        r = self.raw
        return f"""You are {self.partner_role}, having a short spoken conversation in Japanese with a
beginner learner who just studied this grammar: Lesson {r['number']}: {r['title']}.
Learner's name: {names.get("name")}.

Situation: {self.convo['situation']}
Target grammar for the learner: {self.convo['target']}
Your plan: {self.convo['partner_plan']}

You already opened the conversation with: {self.opener}
Create natural chances for the learner to use the target grammar (ask questions whose natural
answer needs it), but never quiz them or mention grammar. After about 4-6 exchanges, wrap up
naturally.

Rules:
{partner_rules(r['register'])}"""
