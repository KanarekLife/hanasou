import { user } from "./user";
import { exportProgress, importProgress } from "./transfer";
import "./style.css";
import {
  type TranscriptEntry, type Verdict, settings, ses, esc, applyToggles, ensureConnected, send, setStatus,
  setMessageHandler, onMessage, loadTtsOptions, voiceControlHtml, bindVoiceControl, stopPreview, fake, addAttempt, settleAttempt, addBubble, addCoachTip, togglesHtml, bindToggles, controlsHtml, bindControls, voiceParams,
} from "./core";
import { initGrammar, loadLessonIndex, lessonIndex, renderLessonList, openLesson } from "./grammar";
import { attachKanaInput, romajiToKana } from "./romaji";

// ---------------------------------------------------------------- types & state

type Line = { index: number; speaker: "partner" | "you"; plain: string; html: string; en: string };
type Scenario = {
  id: string;
  title: string;
  title_ja_html: string;
  goal: string;
  partner_role: string;
  lines: Line[];
};
type Stage = 1 | 2 | 3;

const STAGES: Record<Stage, { name: string; hint: string }> = {
  1: { name: "Script", hint: "Read your lines from the full script." },
  2: { name: "Subtitles", hint: "No script, but you see what your partner says." },
  3: { name: "Real talk", hint: "Nothing on screen: just listen and speak." },
};

const progress: Record<string, number[]> = JSON.parse(localStorage.getItem("progress") || "{}");

let scenarios: Scenario[] = [];
let current: { scenario: Scenario; stage: Stage } | null = null;
const app = document.querySelector<HTMLDivElement>("#app")!;
// Suggestions for the country field (katakana, as you'd say it in an introduction).
const COUNTRIES = [
  "アメリカ", "イギリス", "カナダ", "オーストラリア", "ニュージーランド", "アイルランド",
  "ポーランド", "ドイツ", "フランス", "イタリア", "スペイン", "ポルトガル", "オランダ",
  "ベルギー", "スイス", "オーストリア", "スウェーデン", "ノルウェー", "デンマーク",
  "フィンランド", "チェコ", "ウクライナ", "ロシア", "ブラジル", "メキシコ", "アルゼンチン",
  "インド", "インドネシア", "タイ", "ベトナム", "フィリピン", "シンガポール", "マレーシア",
];

const stripLong = (s: string) => s.replace(/ー/g, "");

// ---------------------------------------------------------------- home screen

async function loadScenarios() {
  const q = new URLSearchParams({ name: settings.name, country: settings.country });
  scenarios = await (await fetch(`/api/scenarios?${q}`)).json();
}

function renderHome() {
  current = null;
  ses.active = false;
  document.body.dataset.status = "";
  window.scrollTo({ top: 0 });
  app.innerHTML = `
    <header class="top">
      <h1><span class="ja"><ruby>話<rt>はな</rt></ruby>そう</span> <small>Japanese speaking practice</small></h1>
      <div class="settings">
        <label>Your name <input id="set-name" value="${esc(settings.name)}" placeholder="e.g. sutan → スタン"></label>
        <label>Your country <input id="set-country" list="countries" value="${esc(settings.country)}" placeholder="e.g. po-rando"></label>
        <datalist id="countries">${COUNTRIES.map((c) => `<option value="${c}">`).join("")}</datalist>
        <span class="help">
          <button type="button" class="help-icon" aria-label="How to type Japanese" aria-describedby="kana-hint">?</button>
          <span class="kana-hint" id="kana-hint" role="tooltip">Type in romaji and it turns into katakana:<br><span><code>-</code> → ー</span> <span><code>nn</code> → ン</span> <span><code>thi</code> → ティ</span> <span><code>je</code> → ジェ</span></span>
        </span>
        ${voiceControlHtml(false)}
        <span class="account">
          <button type="button" class="link" id="export-progress" title="Download your progress and settings as a file">Export</button> ·
          <button type="button" class="link" id="import-progress" title="Load progress and settings from an exported file">Import</button>
          ${user.auth ? ` · <a href="/auth/logout" title="Log out">${esc(user.name || "Account")} · Log out</a>` : ""}
        </span>
      </div>
    </header>
    ${
      lessonIndex
        ? `<nav class="tracks" role="tablist" aria-label="Practice">
      <button role="tab" data-track="situations">Situations</button>
      <button role="tab" data-track="grammar">Grammar</button>
    </nav>`
        : ""
    }
    <main id="track"></main>`;


  const saveSetting = async (key: "name" | "country", value: string) => {
    // "change" fires before "blur", so finish any trailing "n" here as well.
    let kana = romajiToKana(value.trim(), { katakana: true, final: true });
    // Forgiving about long vowels: ポランド → ポーランド.
    if (key === "country") kana = COUNTRIES.find((c) => stripLong(c) === stripLong(kana)) ?? kana;
    settings[key] = kana || settings[key];
    if (key === "country") app.querySelector<HTMLInputElement>("#set-country")!.value = settings[key];
    localStorage.setItem(key, settings[key]);
    await loadScenarios();
  };
  attachKanaInput(app.querySelector<HTMLInputElement>("#set-name")!, { katakana: true });
  attachKanaInput(app.querySelector<HTMLInputElement>("#set-country")!, { katakana: true });
  app.querySelector<HTMLInputElement>("#set-name")!.onchange = (e) =>
    saveSetting("name", (e.target as HTMLInputElement).value);
  app.querySelector<HTMLInputElement>("#set-country")!.onchange = (e) =>
    saveSetting("country", (e.target as HTMLInputElement).value);
  bindVoiceControl();
  app.querySelector<HTMLButtonElement>("#export-progress")!.onclick = exportProgress;
  app.querySelector<HTMLButtonElement>("#import-progress")!.onclick = importProgress;
  app.querySelectorAll<HTMLButtonElement>(".tracks [data-track]").forEach((b) => {
    b.onclick = () => {
      localStorage.setItem("track", b.dataset.track!);
      renderTrack(b.dataset.track as Track);
    };
  });
  renderTrack(lessonIndex && localStorage.getItem("track") === "grammar" ? "grammar" : "situations");
}

type Track = "situations" | "grammar";

function renderTrack(track: Track) {
  const el = app.querySelector<HTMLElement>("#track")!;
  app.querySelectorAll<HTMLButtonElement>(".tracks [data-track]").forEach((b) =>
    b.setAttribute("aria-selected", String(b.dataset.track === track)),
  );
  if (track === "grammar") return renderLessonList(el);
  el.innerHTML = `
    <div class="cards">
      ${scenarios
        .map((s) => {
          const done = progress[s.id] || [];
          return `
          <article class="card">
            <h2 class="ja">${s.title_ja_html}</h2>
            <h3>${esc(s.title)}</h3>
            <p class="goal">${esc(s.goal)}</p>
            <div class="stages">
              ${([1, 2, 3] as Stage[])
                .map(
                  (st) => `
                <button class="stage ${done.includes(st) ? "done" : ""}" data-id="${s.id}" data-stage="${st}" title="${esc(STAGES[st].hint)}">
                  <span class="num">${done.includes(st) ? "✓" : st}</span><span class="name">${STAGES[st].name}</span>
                </button>`,
                )
                .join("")}
            </div>
          </article>`;
        })
        .join("")}
    </div>`;
  el.querySelectorAll<HTMLButtonElement>("button.stage").forEach((b) => {
    b.onclick = () => startSession(b.dataset.id!, Number(b.dataset.stage) as Stage);
  });
}

// ---------------------------------------------------------------- session screen

function renderSession(scenario: Scenario, stage: Stage) {
  app.innerHTML = `
    <header class="session-top">
      <button id="back" class="icon-btn" title="Back to scenarios" aria-label="Back to scenarios">←</button>
      <div class="title">
        <h1 class="ja">${scenario.title_ja_html}</h1>
        <span class="sub">${esc(scenario.title)}</span>
      </div>
      <div class="header-tools">
        ${stage < 3 ? togglesHtml() : ""}
        ${voiceControlHtml(true)}
      </div>
    </header>
    <div class="session-meta">
      <nav class="steps" aria-label="Stage">
        ${([1, 2, 3] as Stage[])
          .map(
            (st) =>
              `<button class="step ${st === stage ? "active" : ""}" data-stage="${st}" title="${esc(STAGES[st].hint)}" ${st === stage ? 'aria-current="step"' : ""}><span class="num">${st}</span>${STAGES[st].name}</button>`,
          )
          .join("")}
      </nav>
      <p class="goal"><b>Goal</b> ${esc(scenario.goal)}</p>
    </div>
    <section id="stage-view" class="stage-view stage-${stage}">
      ${stage === 1 ? renderScript(scenario) : stage === 2 ? `<div id="chat" class="chat"></div>` : renderBlind()}
    </section>
    ${controlsHtml(
      stage === 1
        ? `<button id="skip" class="ctl" title="Skip this line">Skip line ⏭</button>`
        : `<button id="finish" class="ctl" title="End the conversation">Finish ■</button>`,
    )}`;

  document.querySelector<HTMLButtonElement>("#back")!.onclick = () => {
    send("stop");
    renderHome();
  };
  document.querySelectorAll<HTMLButtonElement>(".steps .step").forEach((b) => {
    const st = Number(b.dataset.stage) as Stage;
    if (st !== stage) b.onclick = () => startSession(scenario.id, st);
  });
  document.querySelector<HTMLButtonElement>("#skip")?.addEventListener("click", () => send("skip"));
  document.querySelector<HTMLButtonElement>("#finish")?.addEventListener("click", () => send("stop"));
  bindToggles();
  bindVoiceControl();
  bindControls();
  // Older attempts on a script line are collapsed; click to expand.
  document.querySelector(".script")?.addEventListener("click", (e) => {
    const att = (e.target as HTMLElement).closest(".attempt.old");
    att?.classList.toggle("open");
  });
}

async function startSession(id: string, stage: Stage) {
  const scenario = scenarios.find((s) => s.id === id)!;
  current = { scenario, stage };
  ses.active = true;
  ses.waitingForYou = false;
  ses.retrying = false;
  setMessageHandler(handleServerMessage);
  stopPreview();
  renderSession(scenario, stage);
  window.scrollTo({ top: 0 });

  setStatus("connecting");
  try {
    await ensureConnected();
  } catch (e) {
    console.error(e);
    setStatus("offline");
    return;
  }
  if (!current || current.scenario.id !== id) return; // user navigated away meanwhile
  setStatus("idle");
  send("start", {
    scenario: id,
    stage,
    name: settings.name,
    country: settings.country,
    // Only when the server offered voice options (older servers ignore unknown fields anyway).
    ...voiceParams(),
  });
}

function renderScript(s: Scenario) {
  return `<ol class="script">
    ${s.lines
      .map(
        (l) => `
      <li class="line ${l.speaker}" data-index="${l.index}">
        <div class="marker" aria-hidden="true"></div>
        <div class="body">
          <div class="who">${l.speaker === "partner" ? "Partner" : "You"}</div>
          <div class="ja">${l.html}</div>
          <div class="en">${esc(l.en)}</div>
          ${l.speaker === "you" ? `<div class="attempts"></div>` : ""}
        </div>
      </li>`,
      )
      .join("")}
  </ol>`;
}

function renderBlind() {
  return `<div class="blind">
    <div class="orb" id="orb"></div>
    <p>Just listen and answer. Press <kbd>R</kbd> to hear it again.</p>
    <p class="count"><span id="turns">0</span> turns</p>
  </div>`;
}

// ---------------------------------------------------------------- server messages

const transcript: TranscriptEntry[] = [];

function scriptLine(index: number) {
  return document.querySelector<HTMLElement>(`.script .line[data-index="${index}"]`);
}

/** Stage 1: add the learner's attempt under the current line, in a "checking" state. */
function addLineAttempt(li: HTMLElement, id: number | undefined, html: string) {
  const box = li.querySelector(".attempts");
  if (!box) return;
  li.dataset.verdict = "checking";
  addAttempt(box, id, html, () => {
    if (li.dataset.verdict === "checking") delete li.dataset.verdict;
  });
}

function handleAssessment(msg: any) {
  const li = scriptLine(msg.index);
  if (!li) return;
  const verdict = msg.verdict as Verdict;
  let att =
    li.querySelector<HTMLElement>(`.attempt[data-attempt="${msg.id}"]`) ??
    li.querySelector<HTMLElement>(".attempt:last-child");
  if (!att) {
    addLineAttempt(li, msg.id, "");
    att = li.querySelector<HTMLElement>(".attempt:last-child")!;
  }
  settleAttempt(att, verdict, msg);
  li.dataset.verdict = verdict;
  if (verdict === "wrong") li.scrollIntoView({ behavior: "smooth", block: "center" });
}

function handleServerMessage(msg: any) {
  if (!current) return;
  const { stage } = current;
  switch (msg.type) {
    case "session_started":
      transcript.length = 0;
      break;

    case "script_position": {
      ses.retrying = false;
      document.querySelectorAll<HTMLElement>(".script .line").forEach((li) => {
        const i = Number(li.dataset.index);
        li.classList.toggle("current", i === msg.index);
        li.classList.toggle("past", i < msg.index);
        // A learner line we moved past without a pass was skipped.
        if (i < msg.index && li.classList.contains("you") && !["ok", "minor"].includes(li.dataset.verdict ?? ""))
          li.dataset.verdict = "skipped";
      });
      scriptLine(msg.index)?.scrollIntoView({ behavior: "smooth", block: "center" });
      break;
    }

    case "your_turn":
      ses.waitingForYou = true;
      ses.retrying = !!msg.retry;
      if (ses.status !== "partner" && ses.status !== "recording") setStatus("you");
      break;

    case "user_said":
      ses.waitingForYou = false;
      ses.retrying = false;
      transcript.push({ role: "you", text: msg.text });
      if (stage === 2) addBubble("you", msg.html, msg.id);
      if (stage === 3) bumpTurns();
      if (stage === 1) {
        const li = document.querySelector<HTMLElement>(".script .line.current");
        if (li) addLineAttempt(li, msg.id, msg.html);
      }
      break;

    case "assessment":
      if (stage === 1) handleAssessment(msg);
      break;

    case "coach":
      if (stage === 2) addCoachTip(msg);
      break;

    case "partner_said":
      ses.waitingForYou = false;
      transcript.push({ role: "partner", text: msg.text });
      if (stage === 2) addBubble("partner", msg.html, msg.id, msg.interrupted);
      if (stage === 3) bumpTurns();
      break;

    case "translation": {
      const el = document.querySelector(`[data-msg="${msg.id}"] .en`);
      if (el) el.textContent = msg.en;
      break;
    }

    case "session_ended":
      ses.waitingForYou = false;
      setStatus("done");
      if (!(progress[current.scenario.id] || []).includes(stage)) {
        progress[current.scenario.id] = [...(progress[current.scenario.id] || []), stage];
        localStorage.setItem("progress", JSON.stringify(progress));
      }
      showReview(msg.transcript as TranscriptEntry[]);
      break;
  }
}

function bumpTurns() {
  const el = document.querySelector("#turns");
  if (el) el.textContent = String(Number(el.textContent) + 1);
}

// ---------------------------------------------------------------- review & feedback

function showReview(entries: TranscriptEntry[]) {
  const view = document.querySelector("#stage-view");
  if (!view || !current) return;
  const { scenario, stage } = current;
  const next = stage < 3 ? ((stage + 1) as Stage) : null;
  const panel = document.createElement("section");
  panel.className = "review";
  panel.innerHTML = `
    <h2>お<ruby>疲<rt>つか</rt></ruby>れさまでした!</h2>
    ${
      entries.length
        ? `<ol class="transcript">${entries
            .map((t) => `<li class="${t.role}"><span class="who">${t.role === "you" ? "You" : "Partner"}</span><span class="ja">${esc(t.text)}</span></li>`)
            .join("")}</ol>`
        : ""
    }
    <div class="review-actions">
      ${entries.some((t) => t.role === "you") ? `<button id="get-feedback" class="primary">Get feedback on my Japanese</button>` : ""}
      <button id="again">Repeat stage ${stage}</button>
      ${next ? `<button id="next" class="${entries.some((t) => t.role === "you") ? "" : "primary"}">Next: stage ${next} (${STAGES[next].name}) →</button>` : ""}
    </div>
    <div id="feedback"></div>`;
  view.appendChild(panel);
  panel.scrollIntoView({ behavior: "smooth" });

  panel.querySelector<HTMLButtonElement>("#again")!.onclick = () => startSession(scenario.id, stage);
  panel.querySelector<HTMLButtonElement>("#next")?.addEventListener("click", () => startSession(scenario.id, next!));
  panel.querySelector<HTMLButtonElement>("#get-feedback")?.addEventListener("click", async (e) => {
    const btn = e.target as HTMLButtonElement;
    btn.disabled = true;
    btn.textContent = "Asking the teacher…";
    const fb = document.querySelector("#feedback")!;
    try {
      const r = await fetch("/api/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scenario: scenario.id, transcript: entries }),
      });
      const data = await r.json();
      fb.innerHTML = `
        <p class="overall">${esc(data.overall || "")}</p>
        <ul class="fb-items">${(data.items || [])
          .map(
            (it: any) => `<li>
              <div class="said ja">${esc(it.said || "")}</div>
              ${it.better && it.better !== it.said ? `<div class="better ja">→ ${it.better_html}</div>` : `<div class="fine">✓ Good</div>`}
              ${it.note ? `<div class="note">${esc(it.note)}</div>` : ""}
            </li>`,
          )
          .join("")}</ul>`;
      btn.remove();
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "Get feedback on my Japanese";
      fb.textContent = `Feedback failed: ${err}`;
    }
  });
}

// ---------------------------------------------------------------- dev-only demo hook

// In `npm run dev` only (stripped from production builds): open a session screen
// without connecting, and feed it fake server messages, e.g. from the console or Playwright:
//   __demo.open("konbini", 1); __demo.msg({ type: "script_position", index: 1 });
if (import.meta.env.DEV) {
  (window as any).__demo = {
    open(id: string, stage: Stage) {
      const scenario = scenarios.find((s) => s.id === id)!;
      current = { scenario, stage };
      ses.active = true;
      setMessageHandler(handleServerMessage);
      ses.waitingForYou = false;
      ses.retrying = false;
      renderSession(scenario, stage);
      setStatus("idle");
    },
    msg: (m: any) => onMessage(m),
    lesson: openLesson,
    fake,
    status: setStatus,
  };
}

// ---------------------------------------------------------------- boot

applyToggles();
initGrammar(renderHome);
Promise.all([loadScenarios(), loadTtsOptions(), loadLessonIndex()])
  .then(renderHome)
  .catch(() => {
    app.innerHTML = `<p class="error">Can't reach the server. Is <code>python main.py</code> running?</p>`;
  });
