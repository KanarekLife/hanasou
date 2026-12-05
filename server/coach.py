"""Judging what the learner said: meaning, not just sound.

Stage 1: compare what STT heard with the script line the learner was meant to say, decide
whether a real partner would understand it, and (if not) produce the partner's in-character
reaction. Stage 2: a coaching tip for each learner line in the free conversation.
"""

import json
from dataclasses import dataclass

from loguru import logger

import jp_text

# Kana similarity at or above this is treated as "said the line": no LLM call needed.
EXACT_MATCH = 0.95

_VERDICTS = ("ok", "minor", "wrong")

SCRIPT_JUDGE_PROMPT = """You are a gentle Japanese coach and also the learner's role-play partner.
The learner (a beginner) is practicing a scripted scene and trying to say a specific line.
You get what the speech recognizer heard. Speech recognition is imperfect: ignore kanji-vs-kana
differences, punctuation, filler words (えっと, あの) and obvious recognition noise.

Judge by MEANING in this situation, not by sound similarity. Ask: would a native speaker in
this scene understand what the learner wants and be able to respond naturally? Wording that
differs from the script but works here (カードは大丈夫ですか instead of カードで払えますか) is
NOT wrong: it's "ok" if natural, "minor" if slightly off.
- "ok": says what the line says (or an equally natural alternative that fits here).
- "minor": a real partner would understand and the conversation can continue, but there's a
  slip worth a tip: casual form in a polite situation (いや vs いいえ), a wrong particle,
  missing です, slightly off word.
- "wrong": ONLY when a real partner would be confused or would understand something else: a different
  word with a different meaning (お会いします "I'll meet you" instead of お願いします "please"),
  answers the wrong thing, key part missing, or unintelligible.

Return JSON only:
{"verdict": "ok" | "minor" | "wrong",
 "coach": "<one short, friendly English sentence for minor/wrong: what you heard vs what fits,
            e.g. 'You said お会いします (I'll meet you); here you want お願いします (please).'
            Empty string for ok.>",
 "correction": "<for minor/wrong: the Japanese the learner should say, normally the script line,
                 with readings as {漢字|かな}. Empty for ok.>",
 "reaction": "<only for wrong: what the partner says IN CHARACTER, reacting naturally to what
              was ACTUALLY heard (a confused echo, a polite 'sorry?') and inviting them to say it
              again. The partner never teaches or tells the learner what to say: the coach tip
              does that. One or two short sentences of Japanese, every kanji word as {漢字|かな}.
              Empty otherwise.>"}"""

FREE_COACH_PROMPT = """You are a gentle Japanese coach watching a beginner's spoken role-play.
You get the recent conversation and the learner's latest line as heard by speech recognition
(ignore kanji-vs-kana differences, punctuation, filler words and obvious recognition noise).

Judge the latest learner line for meaning, grammar, politeness and fit in context:
- "ok": fine and natural enough for this situation.
- "minor": understandable, with a slip worth a tip.
- "wrong": would confuse a listener or means something else.

Return JSON only:
{"verdict": "ok" | "minor" | "wrong",
 "coach": "<one short, friendly English sentence for minor/wrong; empty for ok>",
 "correction": "<for minor/wrong: a better way to say it, readings as {漢字|かな}; empty for ok>"}"""


@dataclass
class Assessment:
    verdict: str
    coach: str = ""
    correction: str = ""  # markup
    reaction: str = ""  # markup, partner's in-character reaction (stage 1, wrong only)

    def to_message(self) -> dict:
        return {
            "verdict": self.verdict,
            "coach": self.coach,
            "correction_html": jp_text.markup_or_auto_ruby_html(self.correction),
            "reaction_html": jp_text.markup_or_auto_ruby_html(self.reaction),
        }


def _parse(raw: str) -> Assessment:
    data = json.loads(raw)
    verdict = data.get("verdict")
    if verdict not in _VERDICTS:
        raise ValueError(f"bad verdict {verdict!r}")
    return Assessment(
        verdict=verdict,
        coach=str(data.get("coach") or "").strip(),
        correction=str(data.get("correction") or "").strip(),
        reaction=str(data.get("reaction") or "").strip() if verdict == "wrong" else "",
    )


def _conversation(transcript: list[dict], last: int = 6) -> str:
    return "\n".join(
        f"{'LEARNER' if t['role'] == 'you' else 'PARTNER'}: {t['text']}" for t in transcript[-last:]
    )


async def judge_script_line(complete, *, scene: str, partner_role: str, script: list[dict],
                            index: int, transcript: list[dict], heard: str) -> Assessment:
    """Stage 1. `complete` is bot.complete (injected to keep this module free of config)."""
    expected = script[index]
    if jp_text.similarity(heard, expected["plain"]) >= EXACT_MATCH:
        return Assessment("ok")
    script_txt = "\n".join(
        f"{'>>' if l['index'] == index else '  '} {'PARTNER' if l['speaker'] == 'partner' else 'LEARNER'}: {l['markup']}"
        for l in script
    )
    user = (
        f"Scene: {scene}\nPartner: {partner_role}\n\nScript (>> marks the learner's current line):\n"
        f"{script_txt}\n\nConversation so far:\n{_conversation(transcript)}\n\n"
        f"Expected line: {expected['plain']}\nHeard: {heard}"
    )
    try:
        return _parse(await complete(SCRIPT_JUDGE_PROMPT, user, json=True))
    except Exception as e:
        # Fall back to sound similarity rather than blocking the lesson.
        logger.warning(f"script judge failed ({e}); falling back to similarity")
        ok = jp_text.similarity(heard, expected["plain"]) >= 0.65
        return Assessment(
            "minor" if ok else "wrong",
            coach="" if ok else "That didn't match the line. Try again.",
            correction=expected["markup"],
        )


async def coach_free_line(complete, *, scene: str, goal: str, transcript: list[dict],
                          heard: str) -> Assessment | None:
    """Stage 2: a tip for the learner's latest line. None if the coach call fails."""
    user = (
        f"Scene: {scene}\nLearner's goal: {goal}\n\nConversation so far:\n"
        f"{_conversation(transcript)}\n\nLatest learner line (heard): {heard}"
    )
    try:
        return _parse(await complete(FREE_COACH_PROMPT, user, json=True))
    except Exception as e:
        logger.warning(f"coach failed: {e}")
        return None


DRILL_JUDGE_PROMPT = """You are a gentle Japanese coach. A beginner is practicing one grammar point by
answering a short spoken prompt. You get the English cue (what they should convey), what the
partner said (if anything), the target grammar, accepted model answers, and what speech
recognition heard. Ignore kanji-vs-kana differences, punctuation, fillers and obvious
recognition noise.

- "ok": conveys what the cue asks, naturally, and uses the target grammar correctly (it does
  not need to match a model answer word for word; natural alternatives are fine).
- "minor": understandable and fits, but a slip worth a tip: avoids or misuses the target form
  while still making sense, a wrong particle, wrong register (casual vs polite), a small
  word-choice issue.
- "wrong": says something else, the target form is wrong in a way that changes the meaning
  (e.g. past instead of negative), or it would confuse a listener.

Return JSON only:
{"verdict": "ok" | "minor" | "wrong",
 "coach": "<one short, friendly English sentence for minor/wrong, pointing at the target grammar; empty for ok>",
 "correction": "<for minor/wrong: the best answer, as close as possible to what they tried, readings as {漢字|かな}; empty for ok>"}"""


async def judge_drill(complete, *, item: dict, register: str, heard: str) -> Assessment:
    """Grammar-lesson Respond step: judge a spoken answer against the cue and target form."""
    answers = item.get("answers", [])
    if any(jp_text.similarity(heard, jp_text.markup_to_plain(a)) >= EXACT_MATCH for a in answers):
        return Assessment("ok")
    user = (
        f"Register: {register}\nCue: {item.get('cue')}\n"
        f"Partner said: {jp_text.markup_to_plain(item.get('partner') or '') or '(nothing)'}\n"
        f"Target grammar: {item.get('target')}\n"
        f"Model answers: {' / '.join(jp_text.markup_to_plain(a) for a in answers)}\n"
        f"Heard: {heard}"
    )
    try:
        return _parse(await complete(DRILL_JUDGE_PROMPT, user, json=True))
    except Exception as e:
        logger.warning(f"drill judge failed ({e}); falling back to similarity")
        best = max((jp_text.similarity(heard, jp_text.markup_to_plain(a)) for a in answers), default=0)
        ok = best >= 0.65
        return Assessment(
            "minor" if ok else "wrong",
            coach="" if ok else "That didn't match. Try again.",
            correction=answers[0] if answers else "",
        )
