// Live wāpuro-romaji → kana conversion for text inputs, so Japanese can be typed
// without an IME. Adapted from anki-card-factory (web/src/lib/romaji.ts), plus:
// a `katakana` mode (for names/countries), sounds used in foreign words (ティ, ジェ,
// ウィ, ファ…), small kana via x/l, n' for ん, and finalizing a trailing "n" on blur.
//
// Default mode: lowercase → hiragana, UPPERCASE → katakana.
// Katakana mode: everything → katakana. "-" → ー in both.

const TABLE: Record<string, string> = {
  a: "あ", i: "い", u: "う", e: "え", o: "お",
  ka: "か", ki: "き", ku: "く", ke: "け", ko: "こ",
  ga: "が", gi: "ぎ", gu: "ぐ", ge: "げ", go: "ご",
  sa: "さ", si: "し", shi: "し", su: "す", se: "せ", so: "そ",
  za: "ざ", zi: "じ", ji: "じ", zu: "ず", ze: "ぜ", zo: "ぞ",
  ta: "た", ti: "ち", chi: "ち", tu: "つ", tsu: "つ", te: "て", to: "と",
  da: "だ", di: "ぢ", du: "づ", de: "で", do: "ど",
  na: "な", ni: "に", nu: "ぬ", ne: "ね", no: "の",
  ha: "は", hi: "ひ", fu: "ふ", hu: "ふ", he: "へ", ho: "ほ",
  ba: "ば", bi: "び", bu: "ぶ", be: "べ", bo: "ぼ",
  pa: "ぱ", pi: "ぴ", pu: "ぷ", pe: "ぺ", po: "ぽ",
  ma: "ま", mi: "み", mu: "む", me: "め", mo: "も",
  ya: "や", yu: "ゆ", yo: "よ",
  ra: "ら", ri: "り", ru: "る", re: "れ", ro: "ろ",
  la: "ら", li: "り", lu: "る", le: "れ", lo: "ろ",
  wa: "わ", wo: "を", nn: "ん", "n'": "ん",
  kya: "きゃ", kyu: "きゅ", kyo: "きょ",
  gya: "ぎゃ", gyu: "ぎゅ", gyo: "ぎょ",
  sha: "しゃ", shu: "しゅ", sho: "しょ", she: "しぇ", sya: "しゃ", syu: "しゅ", syo: "しょ",
  ja: "じゃ", ju: "じゅ", jo: "じょ", je: "じぇ", jya: "じゃ", jyu: "じゅ", jyo: "じょ",
  cha: "ちゃ", chu: "ちゅ", cho: "ちょ", che: "ちぇ", cya: "ちゃ",
  nya: "にゃ", nyu: "にゅ", nyo: "にょ",
  hya: "ひゃ", hyu: "ひゅ", hyo: "ひょ",
  bya: "びゃ", byu: "びゅ", byo: "びょ",
  pya: "ぴゃ", pyu: "ぴゅ", pyo: "ぴょ",
  mya: "みゃ", myu: "みゅ", myo: "みょ",
  rya: "りゃ", ryu: "りゅ", ryo: "りょ",
  fa: "ふぁ", fi: "ふぃ", fe: "ふぇ", fo: "ふぉ", fyu: "ふゅ",
  va: "ゔぁ", vi: "ゔぃ", vu: "ゔ", ve: "ゔぇ", vo: "ゔぉ",
  wi: "うぃ", we: "うぇ", tsa: "つぁ",
  tha: "てゃ", thi: "てぃ", thu: "てゅ", the: "てぇ", tho: "てょ",
  dha: "でゃ", dhi: "でぃ", dhu: "でゅ", dhe: "でぇ", dho: "でょ", twu: "とぅ", dwu: "どぅ",
  xa: "ぁ", xi: "ぃ", xu: "ぅ", xe: "ぇ", xo: "ぉ",
  xya: "ゃ", xyu: "ゅ", xyo: "ょ", xtu: "っ", xtsu: "っ",
};

const toKatakana = (hira: string) =>
  hira.replace(/[ぁ-ゖ]/g, (c) => String.fromCharCode(c.charCodeAt(0) + 0x60));

const isVowel = (c: string) => "aiueo".includes(c);

/** Converts a run of romaji to kana. Incomplete trailing fragments stay as typed. */
function convertRun(s: string, katakana: boolean, final: boolean): string {
  const lower = s.toLowerCase();
  const upper = katakana || (s === s.toUpperCase() && s !== lower);
  let out = "";
  let i = 0;
  while (i < lower.length) {
    const ch = lower[i];
    const next = lower[i + 1];
    // Sokuon: doubled consonant (kk, tt, ...) → っ
    if (ch === next && /[a-z]/.test(ch) && !isVowel(ch) && ch !== "n") {
      out += "っ";
      i += 1;
      continue;
    }
    if (ch === "-") {
      out += "ー";
      i += 1;
      continue;
    }
    // Greedy longest match: 4 → 1 chars.
    let matched = false;
    for (let len = 4; len >= 1; len--) {
      const chunk = lower.slice(i, i + len);
      if (TABLE[chunk]) {
        out += TABLE[chunk];
        i += len;
        matched = true;
        break;
      }
    }
    if (matched) continue;
    // 'n' before a consonant becomes ん; a trailing 'n' only once the user is done.
    if (ch === "n" && ((next && !isVowel(next) && next !== "y") || (!next && final))) {
      out += "ん";
      i += 1;
      continue;
    }
    out += s[i]; // leave incomplete fragment as typed (keeps its case)
    i += 1;
  }
  return upper ? toKatakana(out) : out;
}

export function romajiToKana(input: string, opts: { katakana?: boolean; final?: boolean } = {}): string {
  return input.replace(/[A-Za-z'-]+/g, (run) => convertRun(run, !!opts.katakana, !!opts.final));
}

/**
 * Make a text input convert romaji to kana as you type. Leaves a real Japanese IME
 * alone (composition events), and keeps the caret where it was.
 */
export function attachKanaInput(input: HTMLInputElement, opts: { katakana?: boolean } = {}) {
  const convert = (final: boolean) => {
    const before = input.value;
    const after = romajiToKana(before, { ...opts, final });
    if (after === before) return;
    const fromEnd = before.length - (input.selectionEnd ?? before.length);
    input.value = after;
    const pos = Math.max(0, after.length - fromEnd);
    if (document.activeElement === input) input.setSelectionRange(pos, pos);
  };
  input.addEventListener("input", (e) => {
    if (!(e as InputEvent).isComposing) convert(false);
  });
  input.addEventListener("blur", () => convert(true));
  input.lang = "ja";
  input.autocomplete = "off";
  input.spellcheck = false;
  input.setAttribute("autocapitalize", "off");
}
