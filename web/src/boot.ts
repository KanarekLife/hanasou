// Loads the logged-in user's saved state (progress, settings) into localStorage before the
// app's modules read it, then mirrors every later change of those keys back to the server.

import { user } from "./user";

const SYNCED = new Set([
  "progress", "g-steps", "g-results", "g-avail", "track",
  "name", "country", "furigana", "translation", "voice", "model",
]);

let pending: Record<string, string> = {};
let timer: number | undefined;

function flush(keepalive = false) {
  window.clearTimeout(timer);
  timer = undefined;
  if (!Object.keys(pending).length) return;
  const body = JSON.stringify(pending);
  pending = {};
  fetch("/api/state", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body,
    keepalive,
  }).catch((e) => console.warn("saving state failed", e));
}

async function hydrate() {
  try {
    const r = await fetch("/api/state");
    if (r.status === 401) {
      location.href = "/auth/login";
      return new Promise<never>(() => {});
    }
    if (r.ok) {
      // Per key: the account's saved value wins; keys the account doesn't have yet are
      // uploaded from this browser (so nothing local is lost on a first login).
      const saved = (await r.json()) as Record<string, string>;
      for (const k of SYNCED) {
        if (k in saved) localStorage.setItem(k, saved[k]);
        else {
          const v = localStorage.getItem(k);
          if (v !== null) pending[k] = v;
        }
      }
      flush();
    }
  } catch (e) {
    console.warn("loading saved state failed; using this browser's copy", e);
  }

  const setItem = Storage.prototype.setItem;
  Storage.prototype.setItem = function (key: string, value: string) {
    setItem.call(this, key, value);
    if (this === localStorage && SYNCED.has(key)) {
      pending[key] = value;
      window.clearTimeout(timer);
      timer = window.setTimeout(flush, 800);
    }
  };
  addEventListener("pagehide", () => flush(true));
}

await hydrate();
try {
  Object.assign(user, await (await fetch("/api/me")).json());
} catch {
  /* offline: no account info */
}
await import("./main");
