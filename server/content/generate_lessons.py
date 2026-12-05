"""Generate practice content for each Yokubi grammar lesson (https://yoku.bi, CC BY 4.0).

The lesson text is used only as input so the generator knows what the lesson covers; the
app links to the lesson instead of reproducing it. Each lesson is generated once with a
strong model, reviewed by a second pass, validated, and saved as server/lessons/<id>.json.

Usage (Yokubi sources: git clone https://github.com/Morgawr/yokubi):
    uv run python content/generate_lessons.py --src /path/to/yokubi [--only 1,3,17] [--force]
"""

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT.parent / ".env")

import jp_text  # noqa: E402

OUT = ROOT / "lessons"
MODEL = os.getenv("CONTENT_MODEL", "deepseek-v4-pro")
POLITE_FROM = 17  # Yokubi introduces ます in lesson 17; practice is casual before that

# Lessons that are not practiced (pure reading), or only for understanding.
SKIP = {0}
UNDERSTAND_ONLY = {59}  # colloquial だって: recognize, don't drill production
REVIEW = {28}  # verbs review: mixed review of earlier verb lessons


def lesson_index(src: Path) -> list[dict]:
    """Parse SUMMARY.md: [{number, title, path, url, part}] for every lesson."""
    lessons, part = [], ""
    for line in (src / "src" / "SUMMARY.md").read_text().splitlines():
        m = re.match(r"- \[(Part \d+: [^\]]+)\]", line.strip())
        if m:
            part = m.group(1)
        m = re.match(r"\s*- \[Lesson (\d+): ([^\]]+)\]\(\./(.+?)\.md\)", line)
        if m:
            n, title, rel = int(m.group(1)), m.group(2), m.group(3)
            lessons.append(
                {
                    "number": n,
                    "id": f"lesson-{n:02d}",
                    "title": title,
                    "path": src / "src" / f"{rel}.md",
                    "url": f"https://yoku.bi/{rel}.html",
                    "part": part,
                }
            )
    return lessons


GEN_SYSTEM = """You design spoken-Japanese practice for a beginner who is working through the
Yokubi grammar guide in order. You will get the lesson's text (for reference only: never copy
its explanations or example sentences) and the list of lessons the learner has covered.

Principles:
- Input before output, meaning before form. Every item is a tiny real situation, never a
  mechanical conjugation drill. Sentences must sound like something a real person would say.
- Grammar scope: the LEARNER's expected answers and the target sentences should use grammar
  from the covered lessons (this one and earlier ones). The partner's lines and the context
  may use simple, common later grammar when that makes them more natural (e.g. a か question,
  a polite form), as long as the meaning is easy to follow. Prefer covered grammar when it
  sounds just as natural; never let later grammar be the point of an item.
- REGISTER: {register}. {register_note}
- Vocabulary: very common beginner words (JLPT N5 level), concrete and everyday. The
  learner is not studying vocabulary here, so keep it simple and reuse words.
- Every word containing kanji is written with its reading as {{漢字|かな}}, e.g.
  {{本|ほん}}じゃない。 Words without kanji are written normally. No romaji. No spaces.
- Short sentences (mostly under 15 characters for early lessons).
- Write words the way natives normally write them: 友達, 映画, 勉強, 会社 in kanji (with
  markup), not spelled out in kana. Kana-only only for words normally written in kana.
- Every sentence must make sense in the real world (no "the dog looks at a book"), and use
  normal word order. Unusual constructions (e.g. a topicalized object like パンは私が食べる)
  only with a context that makes them natural, typically as an answer to a partner line.
- In casual speech, use sentence-final particles where a friend naturally would (だよ, じゃないよ,
  ね), but keep the target grammar clearly audible.
- Listen questions ask about MEANING in plain English, never grammar terminology ("topic",
  "direct object", "subject"). English translations must be unambiguous (e.g. "He was my
  friend", not "We were friends" for 友達だった).
- Respond items: give a partner line for almost every item so the learner is replying to
  something; the cue must lead to one clear meaning (avoid cues like "you don't speak
  Japanese every day", which are ambiguous in both languages).

Return JSON only, in exactly this shape:
{{
 "focus": "1-2 sentences in English, in your own words: what to notice and practice in this lesson",
 "vocab": [{{"ja": "markup", "en": "gloss"}}],            // 8-15 words used in the items
 "listen": [                                             // 8 items: hear it, answer a meaning question
   {{"ja": "markup sentence", "en": "translation",
    "question": "short English question about the meaning (answerable only by understanding the grammar point)",
    "choices": ["2-3 short English options"], "answer": 0}}
 ],
 "pairs": [                                              // 4 minimal pairs: same sentence, differing only in the target grammar
   {{"a": {{"ja": "markup", "en": "translation"}}, "b": {{"ja": "markup", "en": "translation"}},
    "contrast": "what differs, e.g. 'past vs non-past'"}}
 ],
 "respond": [                                            // 8 spoken prompts
   {{"partner": "markup: what the partner says to prompt the learner (may be empty if the cue is enough)",
    "cue": "English: what the learner should say/convey, specific enough to have a clear answer",
    "answers": ["markup: 1-3 natural correct answers"],
    "target": "the grammar form this practices, short"}}
 ],
 "convo": {{                                             // a 3-5 turn free mini-conversation, or null if not suitable
   "situation": "1 sentence in English shown to the learner",
   "partner_role": "who the partner is (English)",
   "partner_plan": "English instructions for the AI partner: how to create natural chances for the learner to use the target grammar",
   "opener": "markup: the partner's first line",
   "target": "the grammar the learner should use"
 }}
}}"""

REGISTER_NOTES = {
    "casual": "The partner is a friend; both speak casual plain Japanese (だ/じゃない/plain verbs).",
    "polite": "The partner is an acquaintance, shop staff or colleague; both speak polite です/ます Japanese, unless the lesson is specifically about casual forms.",
}

REVIEW_SYSTEM = """You are a strict native Japanese teacher reviewing practice content for a
beginner. Check every Japanese line for:
1. Naturalness: would a native speaker actually say this in this situation? Fix anything stiff,
   odd, or textbook-unnatural.
2. Correctness: grammar, particles, word choice, and that the English matches the Japanese.
3. Grammar scope: the learner's answers and target sentences use grammar from the covered
   lessons; partner lines may use simple later grammar if it's more natural and easy to follow.
4. Register: {register}.
5. Furigana markup: every kanji word as {{漢字|かな}} with the correct reading in context; no
   markup on kana-only words.
6. Exercise logic: listen answers are correct and the question really needs the grammar point;
   pairs differ only in the target grammar; respond answers truly fit the cue and partner line,
   and list the common natural alternatives.
7. Writing and sense: words normally written in kanji use kanji (with markup), every sentence
   makes real-world sense, listen questions use no grammar terminology, English glosses are
   unambiguous, and casual lines use natural sentence-final particles where a friend would.
Return JSON only: {{"issues": ["short description of each problem you fixed"],
"lesson": <the full corrected lesson object, same shape as the input>}}"""


def covered(lessons: list[dict], n: int) -> str:
    return "\n".join(f"Lesson {l['number']}: {l['title']}" for l in lessons if l["number"] <= n)


async def call_json(client: AsyncOpenAI, system: str, user: str) -> tuple[dict, dict]:
    resp = await client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        response_format={"type": "json_object"},
        extra_body={"thinking": {"type": "enabled"}},
    )
    usage = resp.usage.model_dump() if resp.usage else {}
    return json.loads(resp.choices[0].message.content), usage


# --------------------------------------------------------------------------- validation

_BAD_MARKUP = re.compile(r"\{[^{}|]*\}|\{[^{}]*\|[^{}]*\|")


def check_markup(text: str, where: str, problems: list[str]):
    if not isinstance(text, str):
        problems.append(f"{where}: not a string")
        return
    if _BAD_MARKUP.search(text) or text.count("{") != text.count("}"):
        problems.append(f"{where}: broken markup {text!r}")
    plain = jp_text.markup_to_plain(text)
    if re.search(r"[A-Za-z]{3,}", plain) and "サイズ" not in plain:
        problems.append(f"{where}: romaji/English in Japanese {text!r}")
    # every kanji should be inside markup
    outside = jp_text._MARKUP_RE.sub("", text)
    if re.search(r"[㐀-鿿]", outside):
        problems.append(f"{where}: kanji without reading {text!r}")


def validate(lesson: dict) -> list[str]:
    p: list[str] = []
    if not isinstance(lesson.get("focus"), str) or not lesson["focus"]:
        p.append("focus missing")
    for i, v in enumerate(lesson.get("vocab", [])):
        check_markup(v.get("ja"), f"vocab[{i}]", p)
    for i, it in enumerate(lesson.get("listen", [])):
        check_markup(it.get("ja"), f"listen[{i}]", p)
        ch, ans = it.get("choices"), it.get("answer")
        if not isinstance(ch, list) or len(ch) < 2 or not isinstance(ans, int) or not 0 <= ans < len(ch):
            p.append(f"listen[{i}]: bad choices/answer")
    for i, it in enumerate(lesson.get("pairs", [])):
        check_markup(it.get("a", {}).get("ja"), f"pairs[{i}].a", p)
        check_markup(it.get("b", {}).get("ja"), f"pairs[{i}].b", p)
        if it.get("a", {}).get("ja") == it.get("b", {}).get("ja"):
            p.append(f"pairs[{i}]: a == b")
    for i, it in enumerate(lesson.get("respond", [])):
        if it.get("partner"):
            check_markup(it["partner"], f"respond[{i}].partner", p)
        if not it.get("cue"):
            p.append(f"respond[{i}]: no cue")
        if not it.get("answers"):
            p.append(f"respond[{i}]: no answers")
        for j, a in enumerate(it.get("answers", [])):
            check_markup(a, f"respond[{i}].answers[{j}]", p)
    c = lesson.get("convo")
    if c:
        for k in ("situation", "partner_role", "partner_plan", "opener", "target"):
            if not c.get(k):
                p.append(f"convo.{k} missing")
        if c.get("opener"):
            check_markup(c["opener"], "convo.opener", p)
    return p


# --------------------------------------------------------------------------- main


async def generate(client: AsyncOpenAI, lessons: list[dict], l: dict, sem: asyncio.Semaphore) -> dict:
    n = l["number"]
    register = "polite" if n >= POLITE_FROM else "casual"
    meta = {
        "id": l["id"], "number": n, "title": l["title"], "part": l["part"], "url": l["url"],
        "register": register,
        "kind": "review" if n in REVIEW else "understand" if n in UNDERSTAND_ONLY else "full",
    }
    async with sem:
        t = time.time()
        source = l["path"].read_text()
        user = (
            f"Covered lessons (the learner knows only these):\n{covered(lessons, n)}\n\n"
            f"This lesson: Lesson {n}: {l['title']}\n\n--- lesson text (reference only) ---\n{source}"
        )
        if n in REVIEW:
            user += "\n\nThis is a review lesson: practice a mix of the verb forms from earlier lessons."
        if n in UNDERSTAND_ONLY:
            user += "\n\nThis lesson is for recognition: make listen and pairs rich; respond may be short (3 items); convo null."
        system = GEN_SYSTEM.format(register=register, register_note=REGISTER_NOTES[register])
        draft, u1 = await call_json(client, system, user)

        review_user = (
            f"Covered lessons:\n{covered(lessons, n)}\n\nThis lesson: Lesson {n}: {l['title']}\n\n"
            f"Content to review:\n{json.dumps(draft, ensure_ascii=False)}"
        )
        reviewed, u2 = await call_json(client, REVIEW_SYSTEM.format(register=register), review_user)
        lesson = reviewed.get("lesson") or draft
        problems = validate(lesson)
        if problems:  # one repair round for mechanical problems
            fix_user = review_user.replace(
                json.dumps(draft, ensure_ascii=False), json.dumps(lesson, ensure_ascii=False)
            ) + "\n\nAlso fix these validation problems:\n- " + "\n- ".join(problems)
            reviewed2, u3 = await call_json(client, REVIEW_SYSTEM.format(register=register), fix_user)
            lesson = reviewed2.get("lesson") or lesson
            reviewed.setdefault("issues", []).extend(reviewed2.get("issues", []))
            problems = validate(lesson)
        else:
            u3 = {}
        tokens = sum(u.get("total_tokens", 0) for u in (u1, u2, u3))
        result = {**meta, **lesson, "_review": {"issues": reviewed.get("issues", []), "problems": problems,
                                               "tokens": tokens, "seconds": round(time.time() - t)}}
        print(f"Lesson {n:2d}: {len(reviewed.get('issues', []))} fixes, {len(problems)} problems, "
              f"{tokens} tokens, {time.time() - t:.0f}s", flush=True)
        return result


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, type=Path)
    ap.add_argument("--only", help="comma-separated lesson numbers")
    ap.add_argument("--force", action="store_true", help="regenerate existing lessons")
    ap.add_argument("--concurrency", type=int, default=4)
    args = ap.parse_args()

    lessons = lesson_index(args.src)
    todo = [l for l in lessons if l["number"] not in SKIP]
    if args.only:
        wanted = {int(x) for x in args.only.split(",")}
        todo = [l for l in todo if l["number"] in wanted]
    OUT.mkdir(exist_ok=True)
    if not args.force:
        todo = [l for l in todo if not (OUT / f"{l['id']}.json").exists()]

    client = AsyncOpenAI(api_key=os.environ["DEEPSEEK_API_KEY"], base_url="https://api.deepseek.com/v1")
    sem = asyncio.Semaphore(args.concurrency)

    async def one(l):
        try:
            data = await generate(client, lessons, l, sem)
            (OUT / f"{l['id']}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))
        except Exception as e:
            print(f"Lesson {l['number']}: FAILED {e!r}", flush=True)

    await asyncio.gather(*(one(l) for l in todo))

    # index of all lessons (including skipped ones, so the client can show the full course)
    index = [
        {k: l[k] for k in ("id", "number", "title", "part", "url")}
        | {"available": (OUT / f"{l['id']}.json").exists()}
        for l in lessons
    ]
    (OUT / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
