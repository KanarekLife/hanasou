"""Japanese text helpers: furigana markup, automatic furigana, kana normalization, scoring."""

import difflib
import html
import re
import unicodedata

import pykakasi

_kakasi = pykakasi.kakasi()

# Script markup: {漢字|かんじ}
_MARKUP_RE = re.compile(r"\{([^{}|]+)\|([^{}|]+)\}")
_KANJI_RE = re.compile(r"[㐀-鿿々]")  # CJK ideographs + 々
_PLACEHOLDER_RE = re.compile(r"\{\{(\w+)\}\}")


def fill_placeholders(text: str, values: dict[str, str]) -> str:
    return _PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1), m.group(0)), text)


# LLMs sometimes write 漢字{かんじ} instead of {漢字|かんじ}; any other stray {かな} is dropped.
_LOOSE_RE = re.compile(r"([㐀-鿿々]+)\{([ぁ-ゟ゠-ヿー]+)\}")
_STRAY_RE = re.compile(r"\{[ぁ-ゟ゠-ヿー]+\}")


def normalize_markup(text: str) -> str:
    """Repair loose LLM furigana markup into {漢字|かんじ}."""
    if "{" not in text:
        return text
    text = _LOOSE_RE.sub(r"{\1|\2}", text)
    parts, pos = [], 0
    for m in _MARKUP_RE.finditer(text):  # keep good markup, drop stray {かな} elsewhere
        parts.append(_STRAY_RE.sub("", text[pos : m.start()]))
        parts.append(m.group(0))
        pos = m.end()
    parts.append(_STRAY_RE.sub("", text[pos:]))
    return "".join(parts)


def markup_to_plain(text: str) -> str:
    """{漢字|かんじ} -> 漢字 (what TTS speaks and what we compare against)."""
    return _MARKUP_RE.sub(r"\1", normalize_markup(text))


def markup_to_reading(text: str) -> str:
    """{漢字|かんじ} -> かんじ. What we send to TTS: Flash misreads kanji (袋 -> ほくろ)."""
    return _MARKUP_RE.sub(r"\2", normalize_markup(text))


def markup_to_ruby_html(text: str) -> str:
    """{漢字|かんじ} -> <ruby>漢字<rt>かんじ</rt></ruby>, everything else HTML-escaped."""
    text = normalize_markup(text)
    out, pos = [], 0
    for m in _MARKUP_RE.finditer(text):
        out.append(html.escape(text[pos : m.start()]))
        out.append(_ruby(m.group(1), m.group(2)))
        pos = m.end()
    out.append(html.escape(text[pos:]))
    return "".join(out)


def _ruby(base: str, reading: str) -> str:
    return f"<ruby>{html.escape(base)}<rt>{html.escape(reading)}</rt></ruby>"


def _split_okurigana(orig: str, hira: str) -> str:
    """Put ruby only over the kanji part: 曲がっ/まがっ -> <ruby>曲<rt>ま</rt></ruby>がっ."""
    orig_h = to_hiragana(orig)
    pre = 0
    while pre < min(len(orig), len(hira)) and orig_h[pre] == hira[pre] and not _KANJI_RE.match(orig[pre]):
        pre += 1
    suf = 0
    while (
        suf < min(len(orig), len(hira)) - pre
        and orig_h[-1 - suf] == hira[-1 - suf]
        and not _KANJI_RE.match(orig[-1 - suf])
    ):
        suf += 1
    core, core_reading = orig[pre : len(orig) - suf], hira[pre : len(hira) - suf]
    if not core or not core_reading:
        return html.escape(orig)
    return (
        html.escape(orig[:pre])
        + _ruby(core, core_reading)
        + html.escape(orig[len(orig) - suf :])
    )


def markup_or_auto_ruby_html(text: str) -> str:
    """Ruby from {漢字|かんじ} markup where present; auto furigana for any kanji left unmarked."""
    text = normalize_markup(text)
    out, pos = [], 0
    for m in _MARKUP_RE.finditer(text):
        out.append(auto_ruby_html(text[pos : m.start()]))
        out.append(_ruby(m.group(1), m.group(2)))
        pos = m.end()
    out.append(auto_ruby_html(text[pos:]))
    return "".join(out)


def auto_ruby_html(text: str) -> str:
    """Generate furigana for free text (LLM output, STT transcripts)."""
    out = []
    for seg in _kakasi.convert(text):
        orig, hira = seg["orig"], seg["hira"]
        if _KANJI_RE.search(orig) and hira and hira != orig:
            out.append(_split_okurigana(orig, hira))
        else:
            out.append(html.escape(orig))
    return "".join(out)


def to_hiragana(text: str) -> str:
    """Katakana -> hiragana (char by char, no dictionary)."""
    return "".join(
        chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in text
    )


def reading(text: str) -> str:
    """Full hiragana reading with punctuation/whitespace stripped, for comparison."""
    text = unicodedata.normalize("NFKC", text)
    kana = "".join(seg["hira"] or seg["orig"] for seg in _kakasi.convert(text))
    kana = to_hiragana(kana).lower()
    return "".join(c for c in kana if unicodedata.category(c)[0] in "LN" or c == "ー")


def similarity(said: str, expected: str) -> float:
    """0..1 similarity of what the learner said vs the expected line, compared as kana."""
    a, b = reading(said), reading(expected)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def diff_html(said: str, expected: str) -> str:
    """Expected reading with the parts the learner missed or got wrong highlighted."""
    a, b = reading(said), reading(expected)
    out = []
    for op, _, _, j1, j2 in difflib.SequenceMatcher(None, a, b).get_opcodes():
        chunk = html.escape(b[j1:j2])
        if not chunk:
            continue
        out.append(chunk if op == "equal" else f'<mark>{chunk}</mark>')
    return "".join(out)
