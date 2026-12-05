// Shared pieces of the speaking screens: settings, the voice connection,
// push-to-talk, status line, partner-voice popover and feedback rendering.
import { PipecatClient } from "@pipecat-ai/client-js";
import { ProtobufFrameSerializer, WebSocketTransport } from "@pipecat-ai/websocket-transport";

export type Verdict = "ok" | "minor" | "wrong";
export type TranscriptEntry = { role: "partner" | "you"; text: string };

export const settings = {
  name: localStorage.getItem("name") || "アレックス",
  country: localStorage.getItem("country") || "アメリカ",
  furigana: localStorage.getItem("furigana") !== "off",
  translation: localStorage.getItem("translation") !== "off",
  voice: localStorage.getItem("voice") || "",
  model: localStorage.getItem("model") || "",
};

let client: PipecatClient | null = null;
let connecting: Promise<void> | null = null;

const botAudio = document.querySelector<HTMLAudioElement>("#bot-audio")!;


/** Shared session state. `active` = a screen with push-to-talk is open. */
export const ses = {
  active: false,
  status: "idle" as Status,
  waitingForYou: false,
  retrying: false, // the last your_turn asked to retry the same item
};
/** Where server messages go; set by whichever screen is open. */
export let onMessage: (msg: any) => void = () => {};
export function setMessageHandler(fn: (msg: any) => void) {
  onMessage = fn;
}

export const esc = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

export function applyToggles() {
  document.body.classList.toggle("no-furigana", !settings.furigana);
  document.body.classList.toggle("no-translation", !settings.translation);
}

export const MIC_ICON = `<svg viewBox="0 0 24 24" width="30" height="30" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2.5" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3.5"/></svg>`;

// ---------------------------------------------------------------- connection

/** Dev only: pretend to be connected and record what would be sent. */
export const fake = { on: false, sent: [] as { type: string; data: unknown }[] };

export async function ensureConnected(): Promise<void> {
  if (fake.on) return;
  if (client) return connecting ?? Promise.resolve();
  client = new PipecatClient({
    // Audio over a WebSocket on the page's own origin: passes any HTTPS gateway/auth cookie,
    // no UDP needed. The server sends 24 kHz TTS audio.
    transport: new WebSocketTransport({
      serializer: new ProtobufFrameSerializer(),
      recorderSampleRate: 16000,
      playerSampleRate: 24000,
    }),
    enableMic: true,
    enableCam: false,
    callbacks: {
      onTrackStarted: (track, participant) => {
        if (!participant?.local && track.kind === "audio") {
          botAudio.srcObject = new MediaStream([track]);
          botAudio.play().catch(() => {});
        }
      },
      onBotStartedSpeaking: () => setStatus("partner"),
      onBotStoppedSpeaking: () => {
        if (ses.status === "partner") setStatus(ses.waitingForYou ? "you" : "idle");
      },
      onServerMessage: (msg) => onMessage(msg),
      onDisconnected: () => {
        client = null;
        connecting = null;
        if (ses.active) setStatus("offline");
      },
      onError: (e) => console.error("pipecat error", e),
    },
  });
  connecting = client
    .connect({ wsUrl: `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/ws` })
    .then(() => undefined);
  try {
    await connecting;
  } catch (e) {
    client = null;
    connecting = null;
    throw e;
  }
}

export function send(type: string, data: unknown = {}) {
  if (fake.on) fake.sent.push({ type, data });
  client?.sendClientMessage(type, data);
}

// ---------------------------------------------------------------- partner voice (TTS) settings

export type TtsModel = { id: string; name: string; note?: string };
export type TtsVoice = { id: string; name: string; description?: string; gender?: string; age?: string };
export type TtsOptions = { models: TtsModel[]; voices: TtsVoice[]; default: { model: string; voice: string } };
export let tts: TtsOptions | null = null;

export async function loadTtsOptions() {
  try {
    const r = await fetch("/api/tts-options");
    if (!r.ok) return;
    tts = await r.json();
  } catch {
    return; // older server: no voice settings, the control stays hidden
  }
  // A stored id that the server no longer offers falls back to its default.
  if (!tts!.voices.some((v) => v.id === settings.voice)) settings.voice = tts!.default.voice;
  if (!tts!.models.some((m) => m.id === settings.model)) settings.model = tts!.default.model;
}

export const SPEAKER_ICON = `<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11 5 6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/></svg>`;

export function voiceControlHtml(inSession: boolean) {
  if (!tts) return "";
  const voiceLabel = (v: TtsVoice) =>
    esc([v.name, v.description].filter(Boolean).join(" · "));
  return `
    <span class="voice-set">
      <button type="button" id="voice-btn" class="voice-btn" aria-haspopup="dialog" aria-expanded="false" aria-controls="voice-pop" title="Partner's voice">${SPEAKER_ICON}<span>Voice</span></button>
      <div class="popover" id="voice-pop" role="dialog" aria-label="Partner's voice" hidden>
        <label for="set-voice">Partner's voice</label>
        <div class="row">
          <select id="set-voice">${tts.voices
            .map((v) => `<option value="${esc(v.id)}" title="${esc([v.gender, v.age].filter(Boolean).join(", "))}" ${v.id === settings.voice ? "selected" : ""}>${voiceLabel(v)}</option>`)
            .join("")}</select>
          <button type="button" id="voice-preview" class="preview" aria-label="Play a sample" title="Play a sample">▶</button>
        </div>
        <label for="set-model">Speech model</label>
        <select id="set-model">${tts.models
          .map((m) => `<option value="${esc(m.id)}" ${m.id === settings.model ? "selected" : ""}>${esc(m.name)}</option>`)
          .join("")}</select>
        <p class="pop-note" id="model-note"></p>
        ${inSession ? `<p class="pop-note">Applies from the next start (repeat or switch stage).</p>` : ""}
      </div>
    </span>`;
}

let previewAudio: HTMLAudioElement | null = null;

export function stopPreview() {
  previewAudio?.pause();
  previewAudio = null;
  const btn = document.querySelector<HTMLButtonElement>("#voice-preview");
  if (btn) {
    btn.textContent = "▶";
    btn.classList.remove("playing", "loading");
  }
}

export function bindVoiceControl() {
  const btn = document.querySelector<HTMLButtonElement>("#voice-btn");
  const pop = document.querySelector<HTMLDivElement>("#voice-pop");
  if (!btn || !pop || !tts) return;
  const voiceSel = pop.querySelector<HTMLSelectElement>("#set-voice")!;
  const modelSel = pop.querySelector<HTMLSelectElement>("#set-model")!;
  const play = pop.querySelector<HTMLButtonElement>("#voice-preview")!;
  const note = pop.querySelector<HTMLParagraphElement>("#model-note")!;
  const showNote = () => (note.textContent = tts!.models.find((m) => m.id === settings.model)?.note ?? "");
  showNote();

  const setOpen = (open: boolean) => {
    pop.hidden = !open;
    btn.setAttribute("aria-expanded", String(open));
    if (open) voiceSel.focus();
    else stopPreview();
  };
  btn.onclick = () => setOpen(!!pop.hidden);
  // Close on a click outside or Escape. (Listeners die with the DOM node on re-render.)
  const outside = (e: PointerEvent) => {
    if (!pop.isConnected) return document.removeEventListener("pointerdown", outside);
    if (!pop.hidden && !(e.target as HTMLElement).closest(".voice-set")) setOpen(false);
  };
  document.addEventListener("pointerdown", outside);
  pop.onkeydown = (e) => {
    if (e.key === "Escape") {
      setOpen(false);
      btn.focus();
    }
    e.stopPropagation(); // keep Space/R inside the popover from driving push-to-talk
  };
  pop.onkeyup = (e) => e.stopPropagation();

  voiceSel.onchange = () => {
    settings.voice = voiceSel.value;
    localStorage.setItem("voice", settings.voice);
    stopPreview();
  };
  modelSel.onchange = () => {
    settings.model = modelSel.value;
    localStorage.setItem("model", settings.model);
    showNote();
    stopPreview();
  };
  play.onclick = () => {
    if (previewAudio) return stopPreview();
    const q = new URLSearchParams({ voice: settings.voice, model: settings.model });
    const audio = (previewAudio = new Audio(`/api/tts-preview?${q}`));
    play.textContent = "…";
    play.classList.add("loading");
    audio.onplaying = () => {
      play.textContent = "■";
      play.classList.replace("loading", "playing");
    };
    audio.onended = audio.onerror = () => {
      if (previewAudio === audio) stopPreview();
    };
    audio.play().catch(() => previewAudio === audio && stopPreview());
  };
}

export type Status = "connecting" | "partner" | "you" | "recording" | "thinking" | "idle" | "offline" | "done";
let thinkingTimer: number | undefined;

export const STATUS_TEXT: Record<Status, string> = {
  connecting: "Connecting…",
  partner: "Partner is speaking…",
  you: "Your turn: hold <kbd>Space</kbd> and speak",
  recording: "Listening… release when done",
  thinking: "Processing…",
  idle: "",
  offline: "Disconnected. Go back and try again.",
  done: "Finished",
};

export function setStatus(s: Status) {
  ses.status = s;
  document.body.dataset.status = s;
  const el = document.querySelector("#status");
  if (el) {
    el.innerHTML =
      s === "you" && ses.retrying ? "Try again: hold <kbd>Space</kbd> and speak" : STATUS_TEXT[s];
    el.className = `status ${s}`;
  }
  document.querySelector("#mic")?.classList.toggle("recording", s === "recording");
}

// ---------------------------------------------------------------- hold-to-talk

let pttHeld = false;

export function pttDown() {
  if (pttHeld || !ses.active || (!client && !fake.on)) return;
  pttHeld = true;
  send("ptt", { down: true });
  setStatus("recording");
}

export function pttUp() {
  if (!pttHeld) return;
  pttHeld = false;
  setStatus("thinking");
  // Keep the turn open a moment so the tail of the last word reaches the server.
  setTimeout(() => send("ptt", { down: false }), 300);
  clearTimeout(thinkingTimer);
  thinkingTimer = window.setTimeout(() => {
    if (ses.status === "thinking") setStatus(ses.waitingForYou ? "you" : "idle"); // e.g. nothing was heard
  }, 8000);
}

const isTextField = (t: EventTarget | null) =>
  t instanceof HTMLElement && t.matches("input:not([type=checkbox]), textarea, [contenteditable]");

window.addEventListener("keydown", (e) => {
  if (!ses.active || isTextField(e.target)) return;
  if (e.code === "Space") {
    e.preventDefault();
    if (!e.repeat) pttDown();
  } else if (e.code === "KeyR" && !e.repeat && !e.ctrlKey && !e.metaKey && !e.altKey) {
    send("replay");
  }
});
window.addEventListener("keyup", (e) => {
  if (e.code === "Space" && ses.active) {
    e.preventDefault();
    pttUp();
  }
});
window.addEventListener("blur", pttUp);

export const VERDICT_LABEL: Record<Verdict | "checking", string> = {
  checking: "checking…",
  ok: "",
  minor: "understood",
  wrong: "try again",
};

/** Add a learner attempt to `box` in a "checking" state; older attempts collapse. */
export function addAttempt(box: Element, id: number | undefined, html: string, onStale?: () => void) {
  box.querySelectorAll(".attempt").forEach((a) => a.classList.add("old"));
  const att = document.createElement("div");
  att.className = "attempt checking";
  if (id !== undefined) att.dataset.attempt = String(id);
  att.innerHTML = `<div class="heard"><span class="mark" aria-hidden="true"></span><span class="said ja">${html}</span><span class="state">${VERDICT_LABEL.checking}</span></div>`;
  box.appendChild(att);
  // Don't spin forever if the assessment never arrives.
  window.setTimeout(() => {
    if (att.classList.contains("checking")) {
      att.classList.remove("checking");
      att.querySelector(".state")!.textContent = "";
      onStale?.();
    }
  }, 12000);
  return att;
}

/** Show the verdict and feedback on an attempt. */
export function settleAttempt(att: HTMLElement, verdict: Verdict, m: { coach?: string; correction_html?: string; reaction_html?: string }) {
  att.classList.remove("checking");
  att.classList.add(verdict);
  att.querySelector(".state")!.textContent = VERDICT_LABEL[verdict];
  att.insertAdjacentHTML("beforeend", feedbackHtml(m));
}

export function feedbackHtml(m: { coach?: string; correction_html?: string; reaction_html?: string }) {
  const reaction = m.reaction_html
    ? `<div class="reaction"><span class="who">Partner</span><span class="ja">${m.reaction_html}</span></div>`
    : "";
  const tip = m.coach || m.correction_html
    ? `<div class="coach">${m.coach ? `<p class="tip">${esc(m.coach)}</p>` : ""}${
        m.correction_html ? `<div class="correction"><span class="label">Say</span><span class="ja">${m.correction_html}</span></div>` : ""
      }</div>`
    : "";
  return reaction + tip;
}

export function addBubble(role: "partner" | "you", html: string, id?: number, interrupted = false) {
  const chat = document.querySelector("#chat");
  if (!chat) return;
  const div = document.createElement("div");
  div.className = `bubble ${role}${interrupted ? " interrupted" : ""}`;
  // Partner and learner ids are separate counters on the server.
  if (id !== undefined) div.dataset[role === "partner" ? "msg" : "said"] = String(id);
  div.innerHTML = `<div class="ja">${html}</div>${role === "partner" ? `<div class="en">…</div>` : ""}`;
  chat.appendChild(div);
  div.scrollIntoView({ behavior: "smooth", block: "end" });
}

/** Stage 2: a small tip under the learner's bubble. */
export function addCoachTip(msg: any) {
  const bubble = document.querySelector<HTMLElement>(`.chat .bubble.you[data-said="${msg.id}"]`);
  if (!bubble) return;
  const verdict = msg.verdict as Verdict;
  bubble.dataset.verdict = verdict;
  if (verdict === "ok" || !(msg.coach || msg.correction_html)) return;
  const tip = document.createElement("div");
  tip.className = `chat-tip ${verdict}`;
  tip.innerHTML = feedbackHtml({ coach: msg.coach, correction_html: msg.correction_html });
  bubble.after(tip);
  if (!tip.nextElementSibling) tip.scrollIntoView({ behavior: "smooth", block: "end" });
}


// ---------------------------------------------------------------- shared header / footer bits

export function togglesHtml() {
  return `<div class="toggles" role="group" aria-label="Show">
    <label class="chip"><input type="checkbox" id="t-furi" ${settings.furigana ? "checked" : ""}><span>Furigana</span></label>
    <label class="chip"><input type="checkbox" id="t-trans" ${settings.translation ? "checked" : ""}><span>English</span></label>
  </div>`;
}

export function bindToggles() {
  const bind = (sel: string, key: "furigana" | "translation") => {
    const box = document.querySelector<HTMLInputElement>(sel);
    if (box)
      box.onchange = () => {
        settings[key] = box.checked;
        localStorage.setItem(key, box.checked ? "on" : "off");
        applyToggles();
        box.blur(); // so Space goes back to push-to-talk
      };
  };
  bind("#t-furi", "furigana");
  bind("#t-trans", "translation");
}

/** The fixed footer: status line, Replay, the hold-to-talk mic, and one extra button. */
export function controlsHtml(extra: string) {
  return `<footer class="controls">
      <div id="status" class="status" aria-live="polite"></div>
      <div class="buttons">
        <button id="replay" class="ctl" title="Hear the partner's last line again">↻ Replay <kbd>R</kbd></button>
        <button id="mic" class="mic" aria-label="Hold to talk (Space)" title="Hold to talk (Space)">${MIC_ICON}</button>
        ${extra}
      </div>
    </footer>`;
}

export function bindControls() {
  document.querySelector<HTMLButtonElement>("#replay")!.onclick = () => send("replay");
  const mic = document.querySelector<HTMLButtonElement>("#mic")!;
  mic.onpointerdown = (e) => {
    mic.setPointerCapture(e.pointerId);
    pttDown();
  };
  mic.onpointerup = pttUp;
  mic.onpointercancel = pttUp;
}

/** Voice params for the server, only when it offered voice options. */
export const voiceParams = () => (tts ? { voice: settings.voice, model: settings.model } : {});

// ---------------------------------------------------------------- one-off line audio (no WebRTC)

let lineAudio: HTMLAudioElement | null = null;

/** Play a furigana-markup line in the chosen partner voice via /api/say. */
export function sayLine(markup: string, onEnd?: () => void): HTMLAudioElement {
  stopLine();
  const q = new URLSearchParams({ text: markup, ...(voiceParams() as Record<string, string>) });
  const audio = (lineAudio = new Audio(`/api/say?${q}`));
  audio.onended = audio.onerror = () => {
    if (lineAudio === audio) lineAudio = null;
    onEnd?.();
  };
  audio.play().catch(() => onEnd?.());
  return audio;
}

export function stopLine() {
  lineAudio?.pause();
  lineAudio = null;
}
