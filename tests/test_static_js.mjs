#!/usr/bin/env node
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const appJsPath = path.resolve(__dirname, "..", "static", "app.js");
const htmlPath = path.resolve(__dirname, "..", "static", "index.html");
const goldenPath = path.resolve(__dirname, "golden_vectors.json");

const html = fs.readFileSync(htmlPath, "utf8");
assert.ok(html.includes('href="/static/styles.css"'), "static/index.html must reference external stylesheet");
assert.ok(html.includes('src="/static/app.js"'), "static/index.html must reference external script");
assert.ok(!/<script>[\s\S]*?<\/script>/.test(html), "static/index.html must have no inline <script> (strict CSP)");
assert.ok(!/\sstyle="/.test(html), "static/index.html must have no inline style attributes (strict CSP)");

let js = fs.readFileSync(appJsPath, "utf8");
const initMarker = "// --- Event Bindings ---";
const cutIdx = js.indexOf(initMarker);
assert.ok(cutIdx !== -1, "Expected Event Bindings marker in static/app.js");
js = js.slice(0, cutIdx);

const storageMap = new Map();
let quotaShouldThrow = false;
let metaRuntimeStatic = false;
let fetchCalls = 0;

const sandbox = {
  console,
  URL,
  URLSearchParams,
  AbortController,
  setTimeout,
  clearTimeout,
  document: {
    getElementById: () => ({ value: "", checked: false, textContent: "", innerHTML: "", classList: { toggle() {}, add() {}, remove() {} } }),
    querySelector: (sel) => (sel === 'meta[name="lexiseal-runtime"]' && metaRuntimeStatic ? { content: "static" } : null),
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
  fetch: async () => {
    fetchCalls += 1;
    throw new Error("unexpected fetch in static unit test");
  },
};

vm.createContext(sandbox);
vm.runInContext(
  js + `
  this.__exports = {
    state, nfc, foldText, cleanFoldText, normalizeTags, isValidPackId,
    scoreFieldIndexed, staticSearch, normalizeStaticEntry,
    staticCreateEntry, staticUpdateEntry, staticDeleteEntry, staticToggleDefault,
    csvEscape, csvUnescapeCell, entriesToCsv, parseCsv, staticImport,
    loadUserDataFromFolder, loadUserDataFromLocalStorage, detectMode,
    indexEntry
  };
`,
  sandbox
);

const api = sandbox.__exports;
const { state } = api;

// 0. Shared Golden Test Vectors (Go/Python/JS parity)
const golden = JSON.parse(fs.readFileSync(goldenPath, "utf8"));
for (const c of golden.fold_cases) {
  assert.equal(api.foldText(c.input), c.expected_fold, `foldText mismatch for ${c.input}`);
  assert.equal(api.cleanFoldText(c.input), c.expected_clean, `cleanFoldText mismatch for ${c.input}`);
}
for (const c of golden.tag_cases) {
  assert.deepEqual(Array.from(api.normalizeTags(c.input)), c.expected);
}
for (const c of golden.csv_roundtrip_cases) {
  assert.equal(api.csvEscape(c.raw), c.escaped);
  assert.equal(api.csvUnescapeCell(api.csvEscape(c.raw)), c.raw);
}

// D2: detectMode skips /api/health when static runtime meta is present
metaRuntimeStatic = true;
fetchCalls = 0;
await api.detectMode();
assert.equal(state.mode, "static");
assert.equal(fetchCalls, 0, "detectMode must not probe /api/health when lexiseal-runtime=static");
metaRuntimeStatic = false;

// Seed minimal repo packs
state.mode = "static";
state.repoPacks = [
  {
    id: "birth_certificates",
    name: "Birth Certificates",
    origin: "repo_default",
    entries: [
      api.indexEntry({ id: "bc-1", vi: "Bản chính", en: "Original", doc_types: ["BC"], tags: ["birth"], status: "definitive" }),
      api.indexEntry({ id: "bc-2", vi: "(Bản chính)", en: "(The Original)", doc_types: ["BC"], tags: ["birth"], status: "definitive" }),
      api.indexEntry({ id: "bc-3", vi: "ĐĂNG KÝ LẠI", en: "RE-REGISTRATION", doc_types: ["BC"], tags: ["birth"], status: "definitive" }),
    ],
  },
  {
    id: "marriage_certificates",
    name: "Marriage Certificates",
    origin: "repo_default",
    entries: [],
  },
];

// 1. cleanFoldText & scoreFieldIndexed ranking parity
const resBanChinh = api.staticSearch({ q: "ban chinh", dir: "vi-en" });
assert.equal(resBanChinh.results[0].id, "bc-1", "Exact folded match 'Bản chính' must rank above '(Bản chính)'");
const resReReg = api.staticSearch({ q: "re registration", dir: "en-vi" });
assert.equal(resReReg.results[0].id, "bc-3", "cleanFoldText must match 'RE-REGISTRATION'");
assert.equal(resReReg.results[0].match_type, "exact");

// 2. Reserved pack IDs & '..' entry ID
assert.equal(api.isValidPackId("all"), false);
assert.equal(api.isValidPackId("user"), false);
assert.throws(() => api.normalizeStaticEntry({ id: "a..b", vi: "X", en: "Y" }, "user_custom"));

// 3. L3 + S3: CSV formula neutralization + lossless round-trip + prototype pollution guard
const csvOut = api.entriesToCsv([
  { pack_id: "user_custom", entry: { id: "f-1", vi: "- Bản chính", en: "=SUM(A1)", doc_types: ["BC"], tags: ["t1"], notes: "+note" } },
]);
const parsedCsv = api.parseCsv(csvOut);
assert.equal(parsedCsv.length, 1);
assert.equal(parsedCsv[0].vi, "- Bản chính", "CSV round-trip must restore leading '-'");
assert.equal(parsedCsv[0].en, "=SUM(A1)", "CSV round-trip must restore leading '='");
assert.equal(parsedCsv[0].notes, "+note", "CSV round-trip must restore leading '+'");

const protoRows = api.parseCsv("vi,en,__proto__,constructor\nMột,One,polluted,bad\n");
assert.equal(Object.getPrototypeOf(protoRows[0]), null, "parseCsv rows must use null prototype");
assert.equal(({}).polluted, undefined, "parseCsv must not pollute Object.prototype");

// 4. parseCsv CR-only, mid-field quote, and unclosed quote
const crRows = api.parseCsv("vi,en\rMột,One\rHai,Two\r");
assert.equal(crRows.length, 2);
assert.equal(crRows[1].en, "Two");
const midQuote = api.parseCsv('vi,en\n12" pipe,Next\n');
assert.equal(midQuote.length, 1);
assert.equal(midQuote[0].vi, '12" pipe');
assert.equal(midQuote[0].en, "Next");
assert.throws(() => api.parseCsv('vi,en\n"unclosed,value'));

// 5. L5: staticImport rejects invalid pack_id (parity with Go/Python)
await assert.rejects(() => api.staticImport({
  format: "json",
  mode: "merge",
  pack_id: "",
  content: JSON.stringify({ packs: [{ pack_id: "invalid pack!", entries: [{ id: "x", vi: "A", en: "B" }] }] }),
}), "staticImport must reject invalid pack_id");

// 6. staticImport: replace mode + BOM + L1 merge field updates + L2 global repo_default dedup
const bomBundle = "\uFEFF" + JSON.stringify({
  packs: [
    { pack_id: "birth_certificates", entries: [{ id: "imp-1", vi: "Mục một", en: "Item one", status: "definitive", notes: "Keep me", occurrences: [{ doc_types: ["BC"], status: "definitive" }] }] },
    { pack_id: "marriage_certificates", entries: [{ id: "imp-2", vi: "Mục hai", en: "Item two", status: "corpus" }] },
  ],
  overrides: { disabled_defaults: ["bc-1", ""] },
});
const impRes = await api.staticImport({ format: "json", mode: "replace", pack_id: "", content: bomBundle });
assert.equal(impRes.added, 2);
const ucPack = state.userPacks.find((p) => p.id === "user_custom");
assert.equal(ucPack.entries.length, 2, "Second remapped pack must not wipe first remapped pack in replace mode");
assert.deepEqual(Array.from(state.overrides.disabled_defaults), ["bc-1"], "Empty override strings must be filtered out");

// L2: importing a duplicate of an active repo_default pair must be skipped
const repoDupRes = await api.staticImport({
  format: "json",
  mode: "merge",
  pack_id: "user_custom",
  content: JSON.stringify({ pack_id: "user_custom", entries: [{ id: "dup-repo-pair", vi: "(Bản chính)", en: "(The Original)" }] }),
});
assert.equal(repoDupRes.added, 0, "Active repo_default (vi, en) duplicate must not be added");
assert.equal(repoDupRes.skipped, 1, "Active repo_default (vi, en) duplicate must be counted as skipped");

// L1: merge preserves non-empty notes when incoming is empty, AND updates fields when incoming is non-empty!
await api.staticImport({
  format: "json",
  mode: "merge",
  pack_id: "user_custom",
  content: JSON.stringify({
    pack_id: "user_custom",
    entries: [{ id: "imp-1", vi: "Mục một", en: "Item one", status: "corpus", notes: "", occurrences: [{ doc_types: ["BC"], status: "definitive" }] }],
  }),
});
let merged1 = state.userPacks.find((p) => p.id === "user_custom").entries.find((e) => e.id === "imp-1");
assert.equal(merged1.status, "definitive", "merge must not downgrade status");
assert.equal(merged1.notes, "Keep me", "merge must not overwrite non-empty notes with empty string");
assert.equal(merged1.occurrences.length, 1, "merge must deduplicate identical occurrences");

await api.staticImport({
  format: "json",
  mode: "merge",
  pack_id: "user_custom",
  content: JSON.stringify({
    pack_id: "user_custom",
    entries: [{ id: "imp-1", vi: "Mục một mới", en: "Item one updated", notes: "Updated note", doc_year: "2026" }],
  }),
});
merged1 = state.userPacks.find((p) => p.id === "user_custom").entries.find((e) => e.id === "imp-1");
assert.equal(merged1.vi, "Mục một mới", "L1: ID-matched merge must update vi");
assert.equal(merged1.en, "Item one updated", "L1: ID-matched merge must update en");
assert.equal(merged1.notes, "Updated note", "L1: merge must update non-empty notes");
assert.equal(merged1.doc_year, "2026", "L1: merge must update doc_year");

// Failed replace import must roll back state cleanly
await assert.rejects(() => api.staticImport({
  format: "json",
  mode: "replace",
  pack_id: "user_custom",
  content: JSON.stringify({ pack_id: "user_custom", entries: [{ id: "x", vi: "", en: "Bad" }] }),
}));
assert.equal(state.userPacks.find((p) => p.id === "user_custom").entries.length, 2, "Failed replace import must not wipe existing entries");

// 7. staticUpdateEntry must reject duplicate active (vi, en) pairs and invalid pack_id
await assert.rejects(() => api.staticUpdateEntry("imp-2", { vi: "Mục một mới", en: "Item one updated" }));
await assert.rejects(() => api.staticUpdateEntry("imp-2", { pack_id: "all" }));

// 8. QuotaExceededError in browser-only mode must reject and roll back state
quotaShouldThrow = true;
await assert.rejects(() => api.staticCreateEntry({ pack_id: "user_custom", vi: "Tràn bộ nhớ", en: "Quota Fail" }));
quotaShouldThrow = false;
assert.equal(state.userPacks.find((p) => p.id === "user_custom").entries.length, 2, "Failed localStorage write must roll back memory");

// 9. S2: loadUserDataFromLocalStorage sanitizes/skips untrusted status or bad entries
storageMap.set("lexiseal_user_data_v1", JSON.stringify({
  userPacks: [{
    id: "user_custom",
    name: "User",
    entries: [
      { id: "ok-1", vi: "Hợp lệ", en: "Valid", status: "corpus", tags: ["A/B"] },
      { id: "bad-status", vi: "Xấu", en: "Evil", status: "evil\" onclick=alert(1)" },
    ],
  }],
}));
api.loadUserDataFromLocalStorage();
const loadedUc = state.userPacks.find((p) => p.id === "user_custom");
assert.equal(loadedUc.entries.length, 1, "S2: corrupt/untrusted entry must be filtered out on load");
assert.equal(loadedUc.entries[0].id, "ok-1");
assert.deepEqual(Array.from(loadedUc.entries[0].tags), ["a-b"]);

// 10. loadUserDataFromFolder resets stale userPacks when folder has overrides.json only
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

// 11. Golden import_restore_cases (overrides staged before pack import loop)
for (const rc of golden.import_restore_cases) {
  state.repoPacks = [{
    id: rc.repo_entry.pack_id,
    name: rc.repo_entry.pack_id,
    origin: "repo_default",
    entries: [api.indexEntry({ id: rc.repo_entry.id, vi: rc.repo_entry.vi, en: rc.repo_entry.en, status: "definitive" })],
  }];
  state.userPacks = [];
  state.overrides = { disabled_defaults: [], disabled_default_packs: [] };
  const rRes = await api.staticImport({ format: "json", mode: "merge", pack_id: "", content: JSON.stringify(rc.backup_bundle) });
  assert.equal(rRes.added, rc.expected_added, `${rc.name}: expected added=${rc.expected_added}, got ${rRes.added}`);
  assert.equal(rRes.skipped, rc.expected_skipped, `${rc.name}: expected skipped=${rc.expected_skipped}, got ${rRes.skipped}`);
  if (rc.followup_merge && rc.expected_after_merge) {
    await api.staticImport({ format: "json", mode: "merge", pack_id: "", content: JSON.stringify(rc.followup_merge) });
    const exp = rc.expected_after_merge;
    const got = state.userPacks.flatMap((p) => p.entries).find((e) => e.id === exp.id);
    assert.ok(got, `${rc.name}: expected entry ${exp.id}`);
    assert.equal(got.vi, exp.vi, `${rc.name}: vi`);
    assert.equal(got.en, exp.en, `${rc.name}: en`);
    assert.equal(got.notes, exp.notes, `${rc.name}: notes`);
    assert.equal(got.doc_year, exp.doc_year, `${rc.name}: doc_year`);
  }
}

console.log("ALL STATIC JS REGRESSION TESTS PASSED!");
