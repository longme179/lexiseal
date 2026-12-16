#!/usr/bin/env node
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const htmlPath = path.resolve(import.meta.dirname, "..", "static", "index.html");
const html = fs.readFileSync(htmlPath, "utf8");
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
assert.ok(scripts.length > 0, "Expected inline <script> in static/index.html");

// Strip the auto-init IIFE and DOM event bindings so we can unit-test the pure/static logic directly.
let js = scripts[scripts.length - 1][1];
const initMarker = "// --- Event Bindings ---";
const cutIdx = js.indexOf(initMarker);
assert.ok(cutIdx !== -1, "Expected Event Bindings marker in static/index.html");
js = js.slice(0, cutIdx);

const storageMap = new Map();
let quotaShouldThrow = false;

const sandbox = {
  console,
  URL,
  URLSearchParams,
  AbortController,
  setTimeout,
  clearTimeout,
  document: {
    getElementById: () => ({ value: "", checked: false, textContent: "", innerHTML: "", classList: { toggle() {}, add() {}, remove() {} } }),
    querySelector: () => null,
    querySelectorAll: () => [],
  },
  window: {},
  localStorage: {
    getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : null),
    setItem: (k, v) => {
      if (quotaShouldThrow) {
        const e = new Error("QuotaExceededError");
        e.name = "QuotaExceededError";
        throw e;
      }
      storageMap.set(k, String(v));
    },
    removeItem: (k) => storageMap.delete(k),
  },
  fetch: async () => { throw new Error("unexpected fetch in static unit test"); },
};

vm.createContext(sandbox);
vm.runInContext(
  js + `
  this.__exports = {
    state, nfc, foldText, cleanFoldText, normalizeTags, isValidPackId,
    scoreFieldIndexed, staticSearch, normalizeStaticEntry,
    staticCreateEntry, staticUpdateEntry, staticDeleteEntry, staticToggleDefault,
    csvEscape, parseCsv, staticImport, loadUserDataFromFolder, loadUserDataFromLocalStorage,
    indexEntry
  };
`,
  sandbox
);

const api = sandbox.__exports;
const { state } = api;

// Seed minimal repo pack
state.mode = "static";
state.repoPacks = [{
  id: "birth_certificates",
  name: "Birth Certificates",
  origin: "repo_default",
  entries: [
    api.indexEntry({ id: "bc-1", vi: "Bản chính", en: "Original", doc_types: ["BC"], tags: ["birth"], status: "definitive" }),
    api.indexEntry({ id: "bc-2", vi: "(Bản chính)", en: "(The Original)", doc_types: ["BC"], tags: ["birth"], status: "definitive" }),
    api.indexEntry({ id: "bc-3", vi: "ĐĂNG KÝ LẠI", en: "RE-REGISTRATION", doc_types: ["BC"], tags: ["birth"], status: "definitive" }),
  ],
}];

// 1. cleanFoldText & scoreFieldIndexed ranking parity (Bug #8/#12)
assert.equal(api.cleanFoldText("RE-REGISTRATION"), "re registration");
assert.equal(api.cleanFoldText("TP/HT-2006"), "tp ht 2006");
assert.deepEqual(Array.from(api.normalizeTags(["civil/status", "--foo_bar--", "Bản chính (2026)"])), ["ban-chinh-2026", "civil-status", "foo-bar"]);
const resBanChinh = api.staticSearch({ q: "ban chinh", dir: "vi-en" });
assert.equal(resBanChinh.results[0].id, "bc-1", "Exact folded match 'Bản chính' must rank above '(Bản chính)'");
const resReReg = api.staticSearch({ q: "re registration", dir: "en-vi" });
assert.equal(resReReg.results[0].id, "bc-3", "cleanFoldText must match 'RE-REGISTRATION'");
assert.equal(resReReg.results[0].match_type, "exact");

// 2. Reserved pack IDs & '..' entry ID (Bug #10/#16)
assert.equal(api.isValidPackId("all"), false);
assert.equal(api.isValidPackId("user"), false);
assert.throws(() => api.normalizeStaticEntry({ id: "a..b", vi: "X", en: "Y" }, "user_custom"));

// 3. csvEscape formula neutralization (Bug #11/#15)
assert.equal(api.csvEscape("=1+1"), "'=1+1");
assert.equal(api.csvEscape("+cmd"), "'+cmd");
assert.equal(api.csvEscape("-10"), "'-10");
assert.equal(api.csvEscape("@sum"), "'@sum");

// 4. parseCsv CR-only, mid-field quote, and unclosed quote (Bug #10/#14)
const crRows = api.parseCsv("vi,en\rMột,One\rHai,Two\r");
assert.equal(crRows.length, 2);
assert.equal(crRows[1].en, "Two");
const midQuote = api.parseCsv('vi,en\n12" pipe,Next\n');
assert.equal(midQuote.length, 1);
assert.equal(midQuote[0].vi, '12" pipe');
assert.equal(midQuote[0].en, "Next");
assert.throws(() => api.parseCsv('vi,en\n"unclosed,value'));

// 5. staticImport: replace mode must not repeatedly wipe remapped user_custom packs, BOM JSON works, rollback on error, merge preserves fields & dedups occurrences (Bug #1/#6/#9)
const bomBundle = "\uFEFF" + JSON.stringify({
  packs: [
    { pack_id: "birth_certificates", entries: [{ id: "imp-1", vi: "Mục một", en: "Item one", status: "definitive", notes: "Keep me", occurrences: [{ doc_types: ["BC"], status: "definitive" }] }] },
    { pack_id: "invalid pack!", entries: [{ id: "imp-2", vi: "Mục hai", en: "Item two", status: "corpus" }] },
  ],
  overrides: { disabled_defaults: ["bc-1", ""] },
});
const impRes = await api.staticImport({ format: "json", mode: "replace", pack_id: "", content: bomBundle });
assert.equal(impRes.added, 2);
const ucPack = state.userPacks.find((p) => p.id === "user_custom");
assert.equal(ucPack.entries.length, 2, "Second remapped pack must not wipe first remapped pack in replace mode");
assert.deepEqual(Array.from(state.overrides.disabled_defaults), ["bc-1"], "Empty override strings must be filtered out");

// Merge re-import must not downgrade status, clobber notes, or duplicate occurrences
const mergeAgain = JSON.stringify({
  pack_id: "user_custom",
  entries: [{ id: "imp-1", vi: "Mục một", en: "Item one", status: "corpus", notes: "", occurrences: [{ doc_types: ["BC"], status: "definitive" }] }],
});
await api.staticImport({ format: "json", mode: "merge", pack_id: "user_custom", content: mergeAgain });
const merged1 = ucPack.entries.find((e) => e.id === "imp-1");
assert.equal(merged1.status, "definitive", "merge must not downgrade status");
assert.equal(merged1.notes, "Keep me", "merge must not overwrite non-empty notes with empty string");
assert.equal(merged1.occurrences.length, 1, "merge must deduplicate identical occurrences");

// Failed replace import must roll back state cleanly
await assert.rejects(() => api.staticImport({
  format: "json",
  mode: "replace",
  pack_id: "user_custom",
  content: JSON.stringify({ pack_id: "user_custom", entries: [{ id: "x", vi: "", en: "Bad" }] }),
}));
assert.equal(state.userPacks.find((p) => p.id === "user_custom").entries.length, 2, "Failed replace import must not wipe existing entries");

// 6. staticUpdateEntry must reject duplicate active (vi, en) pairs and invalid pack_id (Bug #7)
await assert.rejects(() => api.staticUpdateEntry("imp-2", { vi: "Mục một", en: "Item one" }));
await assert.rejects(() => api.staticUpdateEntry("imp-2", { pack_id: "all" }));

// 7. QuotaExceededError in browser-only mode must reject and roll back state (Bug #3)
quotaShouldThrow = true;
await assert.rejects(() => api.staticCreateEntry({ pack_id: "user_custom", vi: "Tràn bộ nhớ", en: "Quota Fail" }));
quotaShouldThrow = false;
assert.equal(state.userPacks.find((p) => p.id === "user_custom").entries.length, 2, "Failed localStorage write must roll back memory");

// 8. loadUserDataFromFolder resets stale userPacks when folder has overrides.json only (Bug #4)
const mockFolderB = {
  name: "FolderB",
  async getFileHandle(name) {
    if (name === "overrides.json") {
      return { async getFile() { return { async text() { return JSON.stringify({ disabled_defaults: ["bc-2"], disabled_default_packs: [] }); } }; } };
    }
    throw new Error("NotFound");
  },
  async getDirectoryHandle() { throw new Error("NotFound"); },
};
await api.loadUserDataFromFolder(mockFolderB);
assert.equal(state.userPacks.length, 0, "Switching to folder without packs/ must clear stale userPacks");
assert.deepEqual(Array.from(state.overrides.disabled_defaults), ["bc-2"]);

console.log("ALL STATIC JS REGRESSION TESTS PASSED!");
