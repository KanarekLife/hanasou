"""Scenario loading and rendering (scripts with furigana, LLM role-play prompts)."""

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import jp_text

SCENARIOS_FILE = Path(__file__).with_name("scenarios.json")


REGISTER_RULES = {
    "polite": "in polite です/ます form",
    "casual": "in casual plain form (だ, plain verbs), like talking to a friend",
}

_RULES = """- Speak only natural spoken Japanese, @@REGISTER@@, using simple beginner vocabulary.
- Say only one short turn (one or two short sentences), then wait for the learner.
- Your text is read aloud by TTS: no romaji, no English, no markdown, no emoji, no stage directions.
- Write EVERY word that contains kanji with its reading, in exactly this format: {漢字|かんじ}
  (kanji, a vertical bar, the reading in hiragana, in braces), like the reference script does.
  Example: {袋|ふくろ}はご{利用|りよう}ですか。{六百五十円|ろっぴゃくごじゅうえん}です。
  Words without kanji are written normally. Never use this format for kana-only words.
- Write normal Japanese text: no spaces between words.
- If the learner changes the topic or says something unexpected, go along with it like a real
  person would: answer briefly and naturally (never apologize for "mishearing"). In a service
  scene, then steer gently back to the task; in a social scene, follow the learner's topic.
- Never ask the same question more than twice in a row. If the learner doesn't answer it,
  rephrase it more simply, offer choices, or make a reasonable assumption and move on.
- React to what the learner ACTUALLY said (it comes from speech recognition). Small slips that are
  still clear: just continue; you may naturally echo the correct form. But never pretend to
  understand something that doesn't make sense or uses the wrong word: react like a real person
  would. Either check what they meant by saying the likely intended phrase correctly
  (learner: 「はい、お会いします」 → you: 「あ、『お{願|ねが}いします』ですね。」 and continue), or ask
  them to say it again simply, e.g. 「すみません、もう{一度|いちど}お{願|ねが}いします。」
- If the learner uses English, stay in character and reply in simple Japanese.
"""


def partner_rules(register: str) -> str:
    """Rules shared by every AI partner (scenarios and grammar-lesson conversations)."""
    return _RULES.replace("@@REGISTER@@", REGISTER_RULES[register])


@dataclass
class Scenario:
    id: str
    title: str
    title_ja: str
    partner_role: str
    goal: str
    raw_lines: list[dict]

    @property
    def partner_speaks_first(self) -> bool:
        return self.raw_lines[0]["speaker"] == "partner"

    def lines(self, names: dict[str, str]) -> list[dict]:
        out = []
        for i, line in enumerate(self.raw_lines):
            ja = jp_text.fill_placeholders(line["ja"], names)
            out.append(
                {
                    "index": i,
                    "speaker": line["speaker"],
                    "markup": ja,
                    "plain": jp_text.markup_to_plain(ja),
                    "html": jp_text.markup_to_ruby_html(ja),
                    "en": jp_text.fill_placeholders(line["en"], names),
                }
            )
        return out

    def summary(self, names: dict[str, str]) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "title_ja_html": jp_text.markup_to_ruby_html(self.title_ja),
            "goal": self.goal,
            "partner_role": self.partner_role,
            "lines": self.lines(names),
        }

    def system_prompt(self, stage: int, names: dict[str, str]) -> str:
        script = "\n".join(
            f"{'PARTNER (you)' if l['speaker'] == 'partner' else 'LEARNER'}: {l['markup']}"
            for l in self.lines(names)
        )
        freedom = (
            "Follow the reference script closely; small natural variations are fine."
            if stage == 2
            else "Use the reference script only as a guide: vary the details (prices, items, "
            "questions, small talk) so the learner has to really listen and improvise."
        )
        return f"""You are role-playing {self.partner_role} in a spoken Japanese practice session \
for a beginner learner (around JLPT N5).

Scene: {self.title}
Learner's goal: {self.goal}
Learner's name: {names.get("name")}. Learner's country: {names.get("country")}.

Reference script the learner has already practiced:
{script}

{freedom}

Rules:
{partner_rules("polite")}- When the scene reaches its natural end, close it politely in character."""


@cache
def _load() -> dict[str, Scenario]:
    data = json.loads(SCENARIOS_FILE.read_text(encoding="utf-8"))
    return {
        s["id"]: Scenario(
            id=s["id"],
            title=s["title"],
            title_ja=s["title_ja"],
            partner_role=s["partner_role"],
            goal=s["goal"],
            raw_lines=s["lines"],
        )
        for s in data["scenarios"]
    }


def all_scenarios() -> list[Scenario]:
    return list(_load().values())


def get_scenario(scenario_id: str) -> Scenario:
    return _load()[scenario_id]
