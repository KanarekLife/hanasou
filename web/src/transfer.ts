// Export/import of saved progress and settings as a JSON file, e.g. to move from a local
// install to a hosted one. Importing writes localStorage, which boot.ts syncs to the account.

const KEYS = [
  "progress", "g-steps", "g-results", "g-avail", "track",
  "name", "country", "furigana", "translation", "voice", "model",
];

export function exportProgress() {
  const data: Record<string, string> = {};
  for (const k of KEYS) {
    const v = localStorage.getItem(k);
    if (v !== null) data[k] = v;
  }
  const blob = new Blob([JSON.stringify({ app: "hanasou", version: 1, data }, null, 1)], {
    type: "application/json",
  });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `hanasou-progress-${new Date().toISOString().slice(0, 10)}.json`;
  a.click();
  URL.revokeObjectURL(a.href);
}

export function importProgress() {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = "application/json,.json";
  input.onchange = async () => {
    const file = input.files?.[0];
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      const data = parsed?.app === "hanasou" ? parsed.data : null;
      if (!data || typeof data !== "object") throw new Error("not a hanasou progress file");
      const keys = KEYS.filter((k) => typeof data[k] === "string");
      if (!confirm(`Replace this account's progress and settings with the file's (${keys.length} items)?`)) return;
      for (const k of keys) localStorage.setItem(k, data[k]);
      // Save to the account right away (boot.ts batches writes), then reload with the new state.
      const body: Record<string, string> = {};
      for (const k of keys) body[k] = data[k];
      const r = await fetch("/api/state", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!r.ok) throw new Error(`saving failed (${r.status})`);
      location.reload();
    } catch (e) {
      alert(`Import failed: ${e instanceof Error ? e.message : e}`);
    }
  };
  input.click();
}
