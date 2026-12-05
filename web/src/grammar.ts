// Grammar track: one short practice session per lesson of the Yokubi grammar guide.
// Steps: 0 Read → 1 Listen & understand → 2 Hear the difference → 3 Respond (voice) → 4 Converse (voice).
import {
  type Verdict, settings, ses, esc, ensureConnected, send, setStatus, setMessageHandler, voiceControlHtml,
  bindVoiceControl, stopPreview, addAttempt, settleAttempt, addBubble, addCoachTip, togglesHtml, bindToggles,
  controlsHtml, bindControls, voiceParams, sayLine, stopLine,
} from "./core";

// ---------------------------------------------------------------- types

type Credit = { name: string; url: string; license: string };
type Kind = "full" | "review" | "understand";
export type LessonSummary = {
  id: string;
  number: number;
  title: string;
  part: string;
  url: string;
  available: boolean;
  register: "casual" | "polite" | string;
  kind: Kind;
  focus: string;
};
type Sentence = { ja: string; html: string; en: string };
type ListenItem = Sentence & { question: string; choices: string[]; answer: number };
type Pair = { a: Sentence; b: Sentence; contrast: string };
type RespondItem = {
  partner: string;
  partner_html: string;
  cue: string;
  answers: string[];
  answers_html: string[];
  target: string;
};
type Convo = { situation: string; partner_role: string; opener: string; opener_html: string; target: string };
type Lesson = LessonSummary & {
  vocab: Sentence[];
  listen: ListenItem[];
  pairs: Pair[];
  respond: RespondItem[];
  convo: Convo | null;
};
type Step = 0 | 1 | 2 | 3 | 4;

const STEP_NAMES: Record<Step, { short: string; title: string }> = {
  0: { short: "Read", title: "Read the lesson" },
  1: { short: "Listen", title: "Listen & understand" },
  2: { short: "Hear the difference", title: "Hear the difference" },
  3: { short: "Respond", title: "Respond" },
  4: { short: "Converse", title: "Converse" },
};

// ---------------------------------------------------------------- stored progress

type ItemResult = { last: Verdict; wrongs: number; seen: number; t: number };
const load = <T,>(key: string, fallback: T): T => {
  try {
    return JSON.parse(localStorage.getItem(key) || "") as T;
  } catch {
    return fallback;
  }
};
/** lesson id → steps done */
const stepsDone: Record<string, number[]> = load("g-steps", {});
/** lesson id → the steps that lesson has (known once opened), for the progress dots */
const stepsAvail: Record<string, number[]> = load("g-avail", {});
/** "lesson-03#2" → result of that respond item */
const results: Record<string, ItemResult> = load("g-results", {});

function markStep(id: string, step: Step) {
  const done = (stepsDone[id] ||= []);
  if (!done.includes(step)) {
    done.push(step);
    localStorage.setItem("g-steps", JSON.stringify(stepsDone));
  }
  document.querySelector(`.lesson-steps .step[data-step="${step}"]`)?.classList.add("done");
}

function recordResult(lesson: string, index: number, verdict: Verdict) {
  const key = `${lesson}#${index}`;
  const r = (results[key] ||= { last: verdict, wrongs: 0, seen: 0, t: 0 });
  r.last = verdict;
  r.seen += 1;
  if (verdict === "wrong") r.wrongs += 1;
  r.t = Date.now();
  localStorage.setItem("g-results", JSON.stringify(results));
}

const defaultSteps = (l: LessonSummary): Step[] => (l.kind === "understand" ? [0, 1, 2, 3] : [0, 1, 2, 3, 4]);

function lessonSteps(l: Lesson): Step[] {
  const steps: Step[] = [0];
  if (l.listen.length) steps.push(1);
  if (l.pairs.length) steps.push(2);
  if (l.respond.length) steps.push(3);
  if (l.convo && l.kind !== "understand") steps.push(4);
  return steps;
}

// ---------------------------------------------------------------- data

let credit: Credit = { name: "Yokubi", url: "https://yoku.bi", license: "CC BY 4.0" };
export let lessonIndex: LessonSummary[] | null = null;
const lessonCache = new Map<string, Promise<Lesson>>();

export async function loadLessonIndex() {
  try {
    const r = await fetch("/api/lessons");
    if (!r.ok) return;
    const data = await r.json();
    credit = data.credit ?? credit;
    lessonIndex = data.lessons;
  } catch {
    // older server: no grammar track
  }
}

function getLesson(id: string): Promise<Lesson> {
  let p = lessonCache.get(id);
  if (!p) {
    p = fetch(`/api/lessons/${encodeURIComponent(id)}`).then((r) => {
      if (!r.ok) throw new Error(`lesson ${id}: ${r.status}`);
      return r.json();
    });
    p.catch(() => lessonCache.delete(id));
    lessonCache.set(id, p);
  }
  return p;
}

const creditHtml = () =>
  `<p class="credit">Grammar lessons: <a href="${esc(credit.url)}" target="_blank" rel="noopener">${esc(credit.name)} (${esc(
    credit.url.replace(/^https?:\/\//, "").replace(/\/$/, ""),
  )})</a>, ${esc(credit.license)}</p>`;

const shuffle = <T,>(a: T[]) => {
  const b = [...a];
  for (let i = b.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [b[i], b[j]] = [b[j], b[i]];
  }
  return b;
};

// ---------------------------------------------------------------- lesson list (home tab)

let goHome: () => void = () => {};

export function initGrammar(home: () => void) {
  goHome = home;
}

export function renderLessonList(el: HTMLElement) {
  if (!lessonIndex) {
    el.innerHTML = `<p class="muted">Grammar lessons aren't available from this server.</p>`;
    return;
  }
  const parts = new Map<string, LessonSummary[]>();
  for (const l of lessonIndex) {
    if (!parts.has(l.part)) parts.set(l.part, []);
    parts.get(l.part)!.push(l);
  }
  const isComplete = (l: LessonSummary) => {
    const avail = stepsAvail[l.id] ?? defaultSteps(l);
    return avail.every((s) => (stepsDone[l.id] || []).includes(s));
  };
  const next = lessonIndex.find((l) => l.available && !isComplete(l));

  el.innerHTML = `
    <div class="lesson-list">
      ${[...parts]
        .map(
          ([part, lessons]) => `
        <section class="part">
          <h2>${esc(part)}</h2>
          <ol class="lessons">
            ${lessons
              .map((l) => {
                if (!l.available)
                  return `<li><a class="lesson-row unavailable" href="${esc(l.url)}" target="_blank" rel="noopener">
                    <span class="lnum">${l.number}</span><span class="ltitle">${esc(l.title)}</span><span class="ext">Read on yoku.bi ↗</span></a></li>`;
                const avail = stepsAvail[l.id] ?? defaultSteps(l);
                const done = stepsDone[l.id] || [];
                const dots = avail
                  .map((s) => `<i class="${done.includes(s) ? "on" : ""}" title="${STEP_NAMES[s as Step].title}"></i>`)
                  .join("");
                return `<li><button class="lesson-row ${l === next ? "next" : ""} ${isComplete(l) ? "complete" : ""}" data-id="${esc(l.id)}">
                  <span class="lnum">${l.number}</span>
                  <span class="ltitle">${esc(l.title)}${l === next ? `<span class="up-next">Up next</span>` : ""}</span>
                  <span class="dots" aria-label="${done.length} of ${avail.length} steps done">${dots}</span>
                </button></li>`;
              })
              .join("")}
          </ol>
        </section>`,
        )
        .join("")}
      ${creditHtml()}
    </div>`;
  el.querySelectorAll<HTMLButtonElement>("button.lesson-row").forEach((b) => {
    b.onclick = () => openLesson(b.dataset.id!);
  });
}

// ---------------------------------------------------------------- lesson screen

const app = document.querySelector<HTMLDivElement>("#app")!;
let lesson: Lesson | null = null;
let step: Step = 0;
let gen = 0; // bumped whenever the step changes, to drop stale async work
let micMode: "none" | "drill" | "convo" = "none";

const WORDS_ICON = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 19V5M8 7h7M8 11h5"/></svg>`;

export async function openLesson(id: string, startStep?: Step) {
  stopPreview();
  app.innerHTML = `<p class="muted loading-lesson">Loading lesson…</p>`;
  let l: Lesson;
  try {
    l = await getLesson(id);
  } catch (e) {
    app.innerHTML = `<p class="error">Couldn't load this lesson. <button id="back-err" class="ghost">Back</button></p>`;
    app.querySelector<HTMLButtonElement>("#back-err")!.onclick = goHome;
    return;
  }
  lesson = l;
  const steps = lessonSteps(l);
  stepsAvail[l.id] = steps;
  localStorage.setItem("g-avail", JSON.stringify(stepsAvail));
  const done = stepsDone[l.id] || [];
  ses.active = false;
  setMessageHandler(onMessage);
  window.scrollTo({ top: 0 });

  const registerNote =
    l.register === "casual" ? "Casual speech: your partner is a friend." : l.register === "polite" ? "Polite speech (です/ます)." : "";
  app.innerHTML = `
    <header class="session-top">
      <button id="back" class="icon-btn" title="Back to lessons" aria-label="Back to lessons">←</button>
      <div class="title">
        <span class="lesson-no">Lesson ${l.number}</span>
        <h1 class="lesson-title">${esc(l.title)}</h1>
        ${l.register ? `<span class="register" title="${esc(registerNote)}">${esc(l.register)}</span>` : ""}
        ${l.kind === "review" ? `<span class="register">review</span>` : ""}
      </div>
      <div class="header-tools">
        ${togglesHtml()}
        ${l.vocab.length ? `<button id="words-btn" class="voice-btn words-btn" aria-expanded="false" aria-controls="glossary" title="Vocabulary">${WORDS_ICON}<span>Words</span></button>` : ""}
        ${voiceControlHtml(true)}
      </div>
    </header>
    <div class="session-meta">
      <nav class="steps lesson-steps" aria-label="Steps">
        ${steps
          .map(
            (s) =>
              `<button class="step ${done.includes(s) ? "done" : ""}" data-step="${s}"><span class="num">${s}</span>${STEP_NAMES[s].short}</button>`,
          )
          .join("")}
      </nav>
    </div>
    <section id="step-view" class="step-view"></section>
    <div id="footer-slot"></div>
    ${creditHtml()}
    ${l.vocab.length ? glossaryHtml(l) : ""}`;

  app.querySelector<HTMLButtonElement>("#back")!.onclick = () => {
    gen++;
    leaveMicMode();
    stopLine();
    stepKeys = null;
    document.body.classList.remove("drawer-open");
    goHome();
  };
  app.querySelectorAll<HTMLButtonElement>(".lesson-steps .step").forEach((b) => {
    b.onclick = () => showStep(Number(b.dataset.step) as Step);
  });
  bindToggles();
  bindVoiceControl();
  bindGlossary();

  const first = startStep ?? steps.find((s) => !done.includes(s)) ?? 0;
  showStep(first);
}

function nextStepAfter(s: Step): Step | null {
  if (!lesson) return null;
  const steps = lessonSteps(lesson);
  return steps[steps.indexOf(s) + 1] ?? null;
}

function nextStepButton(s: Step, primary = true) {
  const n = nextStepAfter(s);
  return n === null
    ? `<button class="${primary ? "primary" : ""}" data-action="lessons">Back to lessons</button>`
    : `<button class="${primary ? "primary" : ""}" data-action="step" data-step="${n}">Next: ${STEP_NAMES[n].title} →</button>`;
}

/** Wire the common data-action buttons inside `root`. */
function bindActions(root: Element) {
  root.querySelectorAll<HTMLButtonElement>("[data-action]").forEach((b) => {
    const a = b.dataset.action;
    if (a === "step") b.onclick = () => showStep(Number(b.dataset.step) as Step);
    else if (a === "lessons") b.onclick = () => app.querySelector<HTMLButtonElement>("#back")!.click();
    else if (a === "again") b.onclick = () => showStep(step);
  });
}

function leaveMicMode() {
  if (micMode !== "none") send("stop");
  micMode = "none";
  ses.active = false;
  ses.waitingForYou = false;
  ses.retrying = false;
  document.body.dataset.status = "";
}

function showStep(s: Step) {
  if (!lesson) return;
  gen++;
  leaveMicMode();
  stopLine();
  stepKeys = null;
  step = s;
  app.querySelectorAll<HTMLElement>(".lesson-steps .step").forEach((b) => {
    const active = Number(b.dataset.step) === s;
    b.classList.toggle("active", active);
    if (active) b.setAttribute("aria-current", "step");
    else b.removeAttribute("aria-current");
  });
  const view = app.querySelector<HTMLElement>("#step-view")!;
  const footer = app.querySelector<HTMLElement>("#footer-slot")!;
  footer.innerHTML = "";
  view.innerHTML = "";
  window.scrollTo({ top: 0 });
  if (s === 0) renderRead(view);
  else if (s === 1) renderListen(view);
  else if (s === 2) renderPairs(view);
  else if (s === 3) void renderRespond(view, footer);
  else renderConverse(view, footer);
}

// ---------------------------------------------------------------- glossary

function glossaryHtml(l: Lesson) {
  return `<aside id="glossary" class="drawer" aria-label="Vocabulary" hidden>
    <div class="drawer-head"><h2>Words</h2><button class="icon-btn" id="glossary-close" aria-label="Close">×</button></div>
    <ul class="vocab">
      ${l.vocab
        .map(
          (v, i) => `<li><button class="say-btn" data-vocab="${i}" aria-label="Hear it" title="Hear it">▶</button>
            <span class="ja">${v.html}</span><span class="v-en">${esc(v.en)}</span></li>`,
        )
        .join("")}
    </ul>
  </aside>`;
}

function bindGlossary() {
  const btn = app.querySelector<HTMLButtonElement>("#words-btn");
  const drawer = app.querySelector<HTMLElement>("#glossary");
  if (!btn || !drawer || !lesson) return;
  const set = (open: boolean) => {
    drawer.hidden = !open;
    btn.setAttribute("aria-expanded", String(open));
    document.body.classList.toggle("drawer-open", open);
  };
  btn.onclick = () => set(!!drawer.hidden);
  drawer.querySelector<HTMLButtonElement>("#glossary-close")!.onclick = () => set(false);
  drawer.onkeydown = (e) => {
    if (e.key === "Escape") {
      set(false);
      btn.focus();
    }
    e.stopPropagation();
  };
  drawer.onkeyup = (e) => e.stopPropagation();
  const vocab = lesson.vocab;
  drawer.querySelectorAll<HTMLButtonElement>("[data-vocab]").forEach((b) => {
    b.onclick = () => sayLine(vocab[Number(b.dataset.vocab)].ja);
  });
  set(false);
}

// ---------------------------------------------------------------- step 0: read

function renderRead(view: HTMLElement) {
  const l = lesson!;
  view.innerHTML = `
    <div class="step-card read">
      <h2>${STEP_NAMES[0].title}</h2>
      ${l.focus ? `<p class="focus">${esc(l.focus)}</p>` : ""}
      ${l.kind === "understand" ? `<p class="muted small">This lesson is mostly about understanding: the listening steps matter most.</p>` : ""}
      <div class="step-actions">
        <a class="button" href="${esc(l.url)}" target="_blank" rel="noopener" id="read-link">Open lesson ${l.number} on yoku.bi ↗</a>
        ${nextStepButton(0)}
      </div>
    </div>`;
  view.querySelector<HTMLAnchorElement>("#read-link")!.onclick = () => markStep(l.id, 0);
  view.querySelector<HTMLButtonElement>("[data-action=step]")?.addEventListener("click", () => markStep(l.id, 0));
  bindActions(view);
}

// ---------------------------------------------------------------- step 1: listen & understand

/** Keyboard for the no-mic steps: R = replay, 1-4 = choose, Enter = next. */
let stepKeys: ((e: KeyboardEvent) => void) | null = null;
window.addEventListener("keydown", (e) => {
  if (!stepKeys || ses.active || e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target as HTMLElement;
  if (t.closest?.("input, select, textarea, .popover, .drawer")) return;
  stepKeys(e);
});

const PLAY_ICON = `<svg viewBox="0 0 24 24" width="26" height="26" fill="currentColor" aria-hidden="true"><path d="M8 5.5v13l11-6.5z"/></svg>`;

function playButton(label = "Play again") {
  return `<button class="play-big" data-play aria-label="${label}" title="${label} (R)">${PLAY_ICON}</button>`;
}

function play(btn: HTMLElement | null, markup: string) {
  btn?.classList.add("playing");
  sayLine(markup, () => btn?.classList.remove("playing"));
}

function renderListen(view: HTMLElement) {
  const l = lesson!;
  const myGen = gen;
  const items = l.listen;
  let i = 0;
  let correct = 0;

  const showItem = () => {
    if (gen !== myGen) return;
    if (i >= items.length) return summary();
    const it = items[i];
    view.innerHTML = `
      <div class="step-card drill">
        <div class="drill-head"><h2>${STEP_NAMES[1].title}</h2><span class="count">${i + 1} / ${items.length}</span></div>
        <div class="listen-row">${playButton()}<p class="question">${esc(it.question)}</p></div>
        <div class="choices">
          ${it.choices.map((c, k) => `<button class="choice" data-k="${k}"><span class="key">${k + 1}</span>${esc(c)}</button>`).join("")}
        </div>
        <div class="reveal" hidden><div class="ja">${it.html}</div><div class="en">${esc(it.en)}</div></div>
        <div class="step-actions">
          <button class="link" id="peek">Show text</button>
          <button class="primary" id="next" hidden>Next →</button>
        </div>
      </div>`;
    const playBtn = view.querySelector<HTMLElement>("[data-play]")!;
    const reveal = view.querySelector<HTMLElement>(".reveal")!;
    const nextBtn = view.querySelector<HTMLButtonElement>("#next")!;
    const peek = view.querySelector<HTMLButtonElement>("#peek")!;
    playBtn.onclick = () => play(playBtn, it.ja);
    peek.onclick = () => {
      reveal.hidden = false;
      peek.hidden = true;
    };
    let answered = false;
    const choose = (k: number) => {
      if (answered) return;
      answered = true;
      if (k === it.answer) correct++;
      view.querySelectorAll<HTMLButtonElement>(".choice").forEach((b, n) => {
        b.disabled = true;
        b.classList.toggle("right", n === it.answer);
        b.classList.toggle("wrong", n === k && k !== it.answer);
      });
      reveal.hidden = false;
      peek.hidden = true;
      nextBtn.hidden = false;
      nextBtn.focus();
    };
    view.querySelectorAll<HTMLButtonElement>(".choice").forEach((b) => (b.onclick = () => choose(Number(b.dataset.k))));
    nextBtn.onclick = () => {
      i++;
      showItem();
    };
    stepKeys = (e) => {
      if (e.code === "KeyR") play(playBtn, it.ja);
      else if (/^Digit[1-9]$/.test(e.code) && Number(e.code.slice(5)) <= it.choices.length) choose(Number(e.code.slice(5)) - 1);
      else if (e.key === "Enter" && answered && document.activeElement !== nextBtn) nextBtn.click();
    };
    play(playBtn, it.ja);
  };

  const summary = () => {
    stepKeys = null;
    markStep(l.id, 1);
    view.innerHTML = `
      <div class="step-card done-card">
        <h2>${correct} / ${items.length} understood</h2>
        <p class="muted">${correct === items.length ? "All clear." : "Listen to the ones you missed again any time."}</p>
        <div class="step-actions"><button data-action="again">Again</button>${nextStepButton(1)}</div>
      </div>`;
    bindActions(view);
  };

  showItem();
}

// ---------------------------------------------------------------- step 2: hear the difference

function renderPairs(view: HTMLElement) {
  const l = lesson!;
  const myGen = gen;
  const pairs = l.pairs;
  let i = 0;
  let correct = 0;

  const showItem = () => {
    if (gen !== myGen) return;
    if (i >= pairs.length) return summary();
    const p = pairs[i];
    const heard: "a" | "b" = Math.random() < 0.5 ? "a" : "b";
    const opt = (key: "a" | "b", n: number) => `
      <button class="pair-opt" data-key="${key}">
        <span class="key">${n}</span>
        <span class="pair-text"><span class="ja">${p[key].html}</span><span class="en" hidden>${esc(p[key].en)}</span></span>
        <span class="say-btn" data-say="${key}" role="button" tabindex="-1" aria-label="Hear it" hidden>▶</span>
      </button>`;
    view.innerHTML = `
      <div class="step-card drill">
        <div class="drill-head"><h2>${STEP_NAMES[2].title}</h2><span class="count">${i + 1} / ${pairs.length}</span></div>
        <div class="listen-row">${playButton()}<p class="question">Which one did you hear?</p></div>
        <div class="pair-opts">${opt("a", 1)}${opt("b", 2)}</div>
        <p class="contrast" hidden>${esc(p.contrast)}</p>
        <div class="step-actions"><button class="primary" id="next" hidden>Next →</button></div>
      </div>`;
    const playBtn = view.querySelector<HTMLElement>("[data-play]")!;
    const nextBtn = view.querySelector<HTMLButtonElement>("#next")!;
    playBtn.onclick = () => play(playBtn, p[heard].ja);
    let answered = false;
    const choose = (key: "a" | "b") => {
      if (answered) return;
      answered = true;
      if (key === heard) correct++;
      view.querySelectorAll<HTMLElement>(".pair-opt").forEach((b) => {
        const k = b.dataset.key as "a" | "b";
        b.classList.add("answered");
        b.classList.toggle("right", k === heard);
        b.classList.toggle("wrong", k === key && key !== heard);
        if (k === heard) b.insertAdjacentHTML("beforeend", `<span class="heard-tag">you heard this</span>`);
        b.querySelector<HTMLElement>(".en")!.hidden = false;
        b.querySelector<HTMLElement>(".say-btn")!.hidden = false;
      });
      view.querySelector<HTMLElement>(".contrast")!.hidden = !p.contrast;
      nextBtn.hidden = false;
      nextBtn.focus();
    };
    view.querySelectorAll<HTMLElement>(".pair-opt").forEach((b) => {
      b.onclick = (e) => {
        const say = (e.target as HTMLElement).closest<HTMLElement>("[data-say]");
        if (say && answered) return play(say, p[say.dataset.say as "a" | "b"].ja);
        choose(b.dataset.key as "a" | "b");
      };
    });
    nextBtn.onclick = () => {
      i++;
      showItem();
    };
    stepKeys = (e) => {
      if (e.code === "KeyR") play(playBtn, p[heard].ja);
      else if (e.code === "Digit1") choose("a");
      else if (e.code === "Digit2") choose("b");
      else if (e.key === "Enter" && answered && document.activeElement !== nextBtn) nextBtn.click();
    };
    play(playBtn, p[heard].ja);
  };

  const summary = () => {
    stepKeys = null;
    markStep(l.id, 2);
    view.innerHTML = `
      <div class="step-card done-card">
        <h2>${correct} / ${pairs.length} heard right</h2>
        <p class="muted">Next you'll say things yourself.</p>
        <div class="step-actions"><button data-action="again">Again</button>${nextStepButton(2)}</div>
      </div>`;
    bindActions(view);
  };

  showItem();
}

// ---------------------------------------------------------------- step 3: respond (voice)

type DrillItem = { lessonId: string; lessonNo: number; index: number; item: RespondItem; review: boolean };

/** Up to 3 respond items from earlier completed lessons, the ones missed before first. */
async function pickReview(l: Lesson): Promise<DrillItem[]> {
  if (!lessonIndex) return [];
  const earlier = lessonIndex.filter((x) => x.available && x.number < l.number && (stepsDone[x.id] || []).includes(3));
  if (!earlier.length) return [];
  const ids = new Set(earlier.map((x) => x.id));
  const scored = Object.entries(results)
    .map(([key, r]) => {
      const [id, idx] = key.split("#");
      return { id, index: Number(idx), r };
    })
    .filter((x) => ids.has(x.id))
    .map((x) => ({ ...x, score: (x.r.last === "wrong" ? 4 : x.r.last === "minor" ? 2 : 0) + Math.min(x.r.wrongs, 3) + Math.random() }))
    .filter((x) => x.score >= 1)
    .sort((a, b) => b.score - a.score);
  const chosen: { id: string; index: number }[] = scored.slice(0, 3);
  // Top up with random items from the most recent completed lessons.
  for (const x of shuffle(earlier.slice(-3))) {
    if (chosen.length >= 3) break;
    try {
      const full = await getLesson(x.id);
      const idx = Math.floor(Math.random() * full.respond.length);
      if (full.respond.length && !chosen.some((c) => c.id === x.id && c.index === idx)) chosen.push({ id: x.id, index: idx });
    } catch {
      /* skip */
    }
  }
  const out: DrillItem[] = [];
  for (const c of chosen.slice(0, 3)) {
    try {
      const full = await getLesson(c.id);
      const item = full.respond[c.index];
      if (item) out.push({ lessonId: full.id, lessonNo: full.number, index: c.index, item, review: true });
    } catch {
      /* skip */
    }
  }
  return out;
}

let drill: {
  items: DrillItem[];
  i: number;
  firstTry: number;
  state: "waiting" | "listening" | "checking" | "ok" | "minor" | "wrong" | "shown";
  attempts: number;
  advanceTimer?: number;
} | null = null;

async function renderRespond(view: HTMLElement, footer: HTMLElement) {
  const l = lesson!;
  const myGen = gen;
  view.innerHTML = `<div class="step-card drill"><p class="muted">Getting ready…</p></div>`;
  const own: DrillItem[] = l.respond.map((item, index) => ({ lessonId: l.id, lessonNo: l.number, index, item, review: false }));
  const review = await pickReview(l);
  if (gen !== myGen) return;
  // Mix the review items in, spread out after the first item.
  const items = [...own];
  review.forEach((r, k) => items.splice(Math.min(items.length, 2 + k * 3), 0, r));
  drill = { items, i: 0, firstTry: 0, state: "waiting", attempts: 0 };

  footer.innerHTML = controlsHtml(`<button id="skip" class="ctl" title="Skip this item">Skip ⏭</button>`);
  bindControls();
  footer.querySelector<HTMLButtonElement>("#skip")!.onclick = () => nextItem(true);

  ses.active = true;
  micMode = "drill";
  stepKeys = null;
  setStatus("connecting");
  try {
    await ensureConnected();
  } catch (e) {
    console.error(e);
    if (gen === myGen) setStatus("offline");
    return;
  }
  if (gen !== myGen) return;
  setStatus("idle");
  showItem();
}

function showItem() {
  const view = app.querySelector<HTMLElement>("#step-view");
  if (!drill || !view || !lesson) return;
  clearTimeout(drill.advanceTimer);
  if (drill.i >= drill.items.length) return respondSummary(view);
  const d = drill.items[drill.i];
  drill.state = "waiting";
  drill.attempts = 0;
  ses.retrying = false;
  view.innerHTML = `
    <div class="step-card drill respond" data-lesson="${esc(d.lessonId)}" data-index="${d.index}">
      <div class="drill-head">
        <h2>${STEP_NAMES[3].title}</h2>
        ${d.review ? `<span class="review-tag">Review · Lesson ${d.lessonNo}</span>` : ""}
        <span class="count">${drill.i + 1} / ${drill.items.length}</span>
      </div>
      ${
        d.item.partner_html
          ? `<div class="partner-line"><span class="who">Partner</span><span class="ja">${d.item.partner_html}</span></div>`
          : ""
      }
      ${d.item.cue ? `<p class="cue">${esc(d.item.cue)}</p>` : ""}
      ${d.item.target ? `<p class="target"><span class="label">Use</span> <span class="ja">${esc(d.item.target)}</span></p>` : ""}
      <div class="attempts"></div>
      <div class="answer" hidden>
        <span class="label">Answer</span>
        ${d.item.answers_html.map((a) => `<div class="ja">${a}</div>`).join("")}
      </div>
      <div class="step-actions">
        <button class="link" id="show-answer">Show answer</button>
        <button class="primary" id="next" hidden>Next →</button>
      </div>
    </div>`;
  const card = view.querySelector<HTMLElement>(".respond")!;
  card.querySelector<HTMLButtonElement>("#show-answer")!.onclick = () => showAnswer(card);
  card.querySelector<HTMLButtonElement>("#next")!.onclick = () => nextItem(false);
  card.querySelector(".attempts")!.addEventListener("click", (e) => {
    (e.target as HTMLElement).closest(".attempt.old")?.classList.toggle("open");
  });
  send("drill_item", { lesson: d.lessonId, index: d.index, ...voiceParams() });
}

function showAnswer(card: HTMLElement) {
  if (!drill) return;
  const d = drill.items[drill.i];
  card.querySelector<HTMLElement>(".answer")!.hidden = false;
  card.querySelector<HTMLElement>("#show-answer")!.hidden = true;
  const next = card.querySelector<HTMLButtonElement>("#next")!;
  next.hidden = false;
  // Peeking counts as a miss for review purposes, unless they'd already got it.
  if (drill.state !== "ok" && drill.state !== "minor") {
    if (drill.state !== "shown") recordResult(d.lessonId, d.index, "wrong");
    drill.state = "shown";
    next.textContent = "Next →";
  }
}

function nextItem(skipped: boolean) {
  if (!drill) return;
  const d = drill.items[drill.i];
  if (skipped && !["ok", "minor", "shown"].includes(drill.state)) recordResult(d.lessonId, d.index, "wrong");
  drill.i++;
  showItem();
}

function respondSummary(view: HTMLElement) {
  const l = lesson!;
  const total = drill!.items.length;
  const first = drill!.firstTry;
  markStep(l.id, 3);
  send("stop");
  micMode = "none";
  ses.active = false;
  setStatus("done");
  app.querySelector<HTMLElement>("#footer-slot")!.innerHTML = "";
  view.innerHTML = `
    <div class="step-card done-card">
      <h2>${first} / ${total} right on the first try</h2>
      <p class="muted">${first === total ? "Great, all of them." : "Missed items come back as review in later lessons."}</p>
      <div class="step-actions"><button data-action="again">Again</button>${nextStepButton(3)}</div>
    </div>`;
  bindActions(view);
}

function onDrillMessage(msg: any) {
  if (!drill) return;
  const d = drill.items[drill.i];
  const card = document.querySelector<HTMLElement>(".respond");
  if (!d || !card) return;
  const sameItem = msg.lesson === d.lessonId && msg.index === d.index;
  switch (msg.type) {
    case "user_said": {
      if (["ok", "minor"].includes(drill.state)) return; // already done; ignore extra speech
      drill.state = "checking";
      drill.attempts++;
      addAttempt(card.querySelector(".attempts")!, msg.id, msg.html);
      break;
    }
    case "drill_result": {
      if (!sameItem) return;
      const verdict = msg.verdict as Verdict;
      const att =
        card.querySelector<HTMLElement>(`.attempt[data-attempt="${msg.id}"]`) ??
        card.querySelector<HTMLElement>(".attempt:last-child") ??
        addAttempt(card.querySelector(".attempts")!, msg.id, "");
      settleAttempt(att, verdict, msg);
      if (drill.state !== "shown") recordResult(d.lessonId, d.index, verdict);
      const wasShown = drill.state === "shown";
      drill.state = verdict;
      const next = card.querySelector<HTMLButtonElement>("#next")!;
      if (verdict === "wrong") {
        card.querySelector<HTMLElement>("#show-answer")!.classList.add("emph");
        if (wasShown) drill.state = "shown";
        break;
      }
      if (drill.attempts === 1 && !wasShown) drill.firstTry++;
      card.querySelector<HTMLElement>("#show-answer")!.hidden = true;
      next.hidden = false;
      ses.waitingForYou = false;
      ses.retrying = false;
      setStatus("idle");
      if (verdict === "ok") {
        // Move on by itself after a beat; minor slips wait so the tip can be read.
        const i = drill.i;
        drill.advanceTimer = window.setTimeout(() => {
          if (drill && drill.i === i && micMode === "drill") nextItem(false);
        }, 1200);
      } else next.focus();
      break;
    }
  }
}

// ---------------------------------------------------------------- step 4: converse (voice)

function renderConverse(view: HTMLElement, footer: HTMLElement) {
  const l = lesson!;
  const c = l.convo!;
  const myGen = gen;
  view.innerHTML = `
    <div class="convo-brief">
      <h2>${STEP_NAMES[4].title}</h2>
      <p>${esc(c.situation)}</p>
      <p class="muted small">Partner: ${esc(c.partner_role)}${c.target ? ` · try to use <span class="ja-inline">${esc(c.target)}</span>` : ""} · 3–5 turns, then Finish.</p>
    </div>
    <div id="chat" class="chat"></div>
    <div id="convo-end"></div>`;
  footer.innerHTML = controlsHtml(`<button id="finish" class="ctl" title="End the conversation">Finish ■</button>`);
  bindControls();
  footer.querySelector<HTMLButtonElement>("#finish")!.onclick = () => send("stop");
  ses.active = true;
  micMode = "convo";
  stepKeys = null;
  setStatus("connecting");
  ensureConnected()
    .then(() => {
      if (gen !== myGen) return;
      setStatus("idle");
      send("convo_start", { lesson: l.id, name: settings.name, ...voiceParams() });
    })
    .catch((e) => {
      console.error(e);
      if (gen === myGen) setStatus("offline");
    });
}

function onConvoMessage(msg: any) {
  switch (msg.type) {
    case "partner_said":
      addBubble("partner", msg.html, msg.id, msg.interrupted);
      break;
    case "translation": {
      const el = document.querySelector(`[data-msg="${msg.id}"] .en`);
      if (el) el.textContent = msg.en;
      break;
    }
    case "user_said":
      addBubble("you", msg.html, msg.id);
      break;
    case "coach":
      addCoachTip(msg);
      break;
    case "session_ended": {
      const l = lesson!;
      micMode = "none";
      ses.active = false;
      setStatus("done");
      markStep(l.id, 4);
      app.querySelector<HTMLElement>("#footer-slot")!.innerHTML = "";
      const idx = lessonIndex?.findIndex((x) => x.id === l.id) ?? -1;
      const nextLesson = lessonIndex?.slice(idx + 1).find((x) => x.available);
      const end = document.querySelector<HTMLElement>("#convo-end")!;
      end.innerHTML = `
        <div class="step-card done-card">
          <h2 class="ja">お<ruby>疲<rt>つか</rt></ruby>れさま!</h2>
          <p class="muted">Lesson ${l.number} done.</p>
          <div class="step-actions">
            <button data-action="again">Talk again</button>
            <button data-action="lessons">All lessons</button>
            ${nextLesson ? `<button class="primary" id="next-lesson">Next: lesson ${nextLesson.number} →</button>` : ""}
          </div>
        </div>`;
      bindActions(end);
      end.querySelector<HTMLButtonElement>("#next-lesson")?.addEventListener("click", () => openLesson(nextLesson!.id));
      end.scrollIntoView({ behavior: "smooth", block: "end" });
      break;
    }
  }
}

// ---------------------------------------------------------------- server messages

function onMessage(msg: any) {
  if (!lesson || micMode === "none") return;
  switch (msg.type) {
    case "your_turn":
      // After a pass the item is finished; don't invite another answer.
      if (micMode === "drill" && drill && (drill.state === "ok" || drill.state === "minor")) return;
      ses.waitingForYou = true;
      ses.retrying = !!msg.retry;
      if (ses.status !== "partner" && ses.status !== "recording") setStatus("you");
      return;
    case "user_said":
      ses.waitingForYou = false;
      ses.retrying = false;
      break;
    case "partner_said":
      ses.waitingForYou = false;
      break;
  }
  if (micMode === "drill") onDrillMessage(msg);
  else onConvoMessage(msg);
}
