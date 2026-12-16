const STATUS_LABELS = {
  definitive: "Bản chuẩn (Definitive)",
  verified_sample: "Mẫu đã kiểm (Verified)",
  session_verified: "Kiểm chứng phiên",
  corpus: "Corpus",
};

const STATUS_RANK = {
  definitive: 4,
  verified_sample: 3,
  session_verified: 2,
  corpus: 1,
};

const VALID_DIRECTIONS = ["vi->en", "en->vi", "bidirectional"];
const VALID_STATUSES = ["definitive", "verified_sample", "session_verified", "corpus"];
const PACK_ID_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;
const ENTRY_ID_RE = /^[^\s/\\]{1,128}$/;
const TAG_RE = /^[a-z0-9][a-z0-9-]{0,47}$/;
const RESERVED_PACK_IDS = new Set([
  "all", "user",
  "con", "prn", "aux", "nul",
  "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
  "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
]);
const CSV_COLUMNS = [
  "id",
  "pack_id",
  "vi",
  "en",
  "doc_types",
  "tags",
  "form_variant",
  "doc_year",
  "form_code",
  "direction_origin",
  "status",
  "notes",
  "source",
];
const LOCAL_STORAGE_KEY = "lexiseal_user_data_v1";
const IDB_NAME = "lexiseal_handles_v1";
const IDB_STORE = "handles";
const IDB_DIR_KEY = "user_dir";
const MAX_IMPORT_BYTES = 10 * 1024 * 1024; // 10 MB
const PAGE_SIZE = 250;
const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);
const DEFAULT_OS_PATHS = {
  windows: "%APPDATA%\\lexiseal\\user-data\\",
  macos: "~/Library/Application Support/lexiseal/user-data/",
  linux: "~/.config/lexiseal/user-data/",
};

const state = {
  mode: "local", // "local" | "static"
  dir: "auto",
  meta: null,
  results: [],
  totalResults: 0,
  limit: PAGE_SIZE,
  debounceTimer: null,
  searchSeq: 0,
  searchAbort: null,
  // Static Web Mode in-memory store
  repoManifest: null,
  repoPacks: [], // [{ id, name, description, entries, origin: "repo_default" }]
  userPacks: [], // [{ id, name, description, entries, origin: "user" }]
  overrides: {
    disabled_defaults: [],
    disabled_default_packs: [],
  },
  dirHandle: null, // File System Access API directory handle
  pendingDirHandle: null, // Saved handle awaiting permission prompt
};

const el = (id) => document.getElementById(id);

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function nfc(val) {
  if (val === null || val === undefined) return "";
  return String(val).normalize("NFC").trim();
}

function foldText(text) {
  if (!text) return "";
  const norm = String(text)
    .replace(/[\u200B-\u200D\uFEFF]/g, "")
    .replace(/\u00A0/g, " ")
    .replace(/[\u2013\u2014]/g, "-")
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/[\u201C\u201D]/g, '"')
    .replace(/đ/g, "d")
    .replace(/Đ/g, "D");
  const nfd = norm.normalize("NFD");
  const stripped = nfd.replace(/[\u0300-\u036f]/g, "");
  return stripped.toLowerCase().trim().split(/\s+/).filter(Boolean).join(" ");
}

function cleanFoldText(text) {
  const f = foldText(text);
  if (!f) return "";
  return f.replace(/[()[\]{}:.,;!?'\"\-/]/g, " ").trim().split(/\s+/).filter(Boolean).join(" ");
}

function tokenize(folded) {
  if (!folded) return [];
  return folded.match(/[a-z0-9]+/g) || [];
}

function hasVietnameseDiacritics(text) {
  if (!text) return false;
  if (text.includes("đ") || text.includes("Đ")) return true;
  const nfd = text.normalize("NFD");
  return /[\u0300-\u036f]/.test(nfd);
}

function normalizeTags(raw) {
  let items = [];
  if (Array.isArray(raw)) {
    items = raw.map((x) => nfc(x));
  } else if (typeof raw === "string") {
    const sep = raw.includes("|") ? "|" : ",";
    items = raw.split(sep).map((x) => nfc(x));
  }
  const seen = new Set();
  const out = [];
  for (const item of items) {
    const slug = foldText(item).replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
    if (slug && TAG_RE.test(slug) && !seen.has(slug)) {
      seen.add(slug);
      out.push(slug);
    }
  }
  return out;
}

function indexEntry(entry) {
  const viFold = foldText(entry.vi);
  const enFold = foldText(entry.en);
  Object.defineProperty(entry, "_idx", {
    value: {
      viFold,
      enFold,
      viClean: cleanFoldText(entry.vi),
      enClean: cleanFoldText(entry.en),
      viNfcLower: nfc(entry.vi).toLowerCase(),
      enNfcLower: nfc(entry.en).toLowerCase(),
      viTokens: new Set(tokenize(viFold)),
      enTokens: new Set(tokenize(enFold)),
    },
    enumerable: false,
    configurable: true,
    writable: true,
  });
  return entry;
}

function isValidPackId(pid) {
  return PACK_ID_RE.test(pid) && !RESERVED_PACK_IDS.has(pid.toLowerCase());
}

function normalizeDocTypes(raw) {
  let items = [];
  if (Array.isArray(raw)) {
    items = raw.map((x) => nfc(x));
  } else if (typeof raw === "string") {
    const sep = raw.includes("|") ? "|" : ",";
    items = raw.split(sep).map((x) => nfc(x));
  }
  const seen = new Set();
  const out = [];
  for (const item of items) {
    if (item && !seen.has(item)) {
      seen.add(item);
      out.push(item);
    }
  }
  return out;
}

function slugifyId(prefix, text, existingIds) {
  const baseTokens = tokenize(foldText(text)).slice(0, 6);
  const slugBody = baseTokens.length ? baseTokens.join("-") : "entry";
  const candidate = `${prefix}-${slugBody}`.slice(0, 120);
  if (!existingIds.has(candidate)) return candidate;
  let idx = 2;
  while (existingIds.has(`${candidate.slice(0, 110)}-${idx}`)) idx += 1;
  return `${candidate.slice(0, 110)}-${idx}`;
}

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

async function detectMode() {
  const runtimeMeta = document.querySelector('meta[name="lexiseal-runtime"]');
  if (runtimeMeta && runtimeMeta.content === "static") {
    state.mode = "static";
    return;
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 800);
  try {
    const res = await fetch("/api/health", { signal: controller.signal, cache: "no-store" });
    if (res.ok) {
      const data = await res.json().catch(() => null);
      if (data && (data.status === "ok" || data.ok === true || data.service)) {
        state.mode = "local";
        return;
      }
    }
  } catch {
    // Fallback to static mode
  } finally {
    clearTimeout(timer);
  }
  state.mode = "static";
}

// --- Static Web Mode Persistence (IndexedDB handle + File System Access API + localStorage) ---

let persistChain = Promise.resolve();

function openHandleDb() {
  if (typeof indexedDB === "undefined") return Promise.resolve(null);
  return new Promise((resolve) => {
    try {
      const req = indexedDB.open(IDB_NAME, 1);
      req.onupgradeneeded = () => {
        if (!req.result.objectStoreNames.contains(IDB_STORE)) {
          req.result.createObjectStore(IDB_STORE);
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

async function idbGetDirHandle() {
  const db = await openHandleDb();
  if (!db) return null;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(IDB_STORE, "readonly");
      const req = tx.objectStore(IDB_STORE).get(IDB_DIR_KEY);
      req.onsuccess = () => resolve(req.result || null);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

async function idbSetDirHandle(handle) {
  const db = await openHandleDb();
  if (!db) return;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(IDB_STORE, "readwrite");
      tx.objectStore(IDB_STORE).put(handle, IDB_DIR_KEY);
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    } catch {
      resolve();
    }
  });
}

async function idbClearDirHandle() {
  const db = await openHandleDb();
  if (!db) return;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(IDB_STORE, "readwrite");
      tx.objectStore(IDB_STORE).delete(IDB_DIR_KEY);
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    } catch {
      resolve();
    }
  });
}

function sanitizeLoadedEntries(rawList, pid, seenIds) {
  if (!Array.isArray(rawList)) return [];
  const out = [];
  for (const raw of rawList) {
    try {
      const norm = normalizeStaticEntry(raw, pid, seenIds);
      if (seenIds.has(norm.id)) continue;
      seenIds.add(norm.id);
      out.push(norm);
    } catch {
      // Skip corrupt or untrusted entry safely
    }
  }
  return out;
}

function snapshotStaticUserData() {
  return {
    userPacks: state.userPacks.map((p) => ({
      ...p,
      entries: (p.entries || []).map((e) => indexEntry(JSON.parse(JSON.stringify(e)))),
    })),
    overrides: {
      disabled_defaults: [...(state.overrides.disabled_defaults || [])],
      disabled_default_packs: [...(state.overrides.disabled_default_packs || [])],
    },
  };
}

function restoreStaticUserData(snap) {
  state.userPacks = snap.userPacks;
  state.overrides = snap.overrides;
}

function loadUserDataFromLocalStorage() {
  try {
    const raw = localStorage.getItem(LOCAL_STORAGE_KEY);
    if (!raw) return;
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === "object") {
      if (Array.isArray(parsed.userPacks)) {
        const seenPids = new Set();
        const seenIds = new Set();
        for (const rp of state.repoPacks) {
          for (const e of rp.entries || []) seenIds.add(e.id);
        }
        const cleaned = [];
        for (const p of parsed.userPacks) {
          if (!p || typeof p !== "object") continue;
          const pid = nfc(p.id || p.pack_id);
          if (!isValidPackId(pid) || isRepoPackId(pid) || seenPids.has(pid)) continue;
          seenPids.add(pid);
          cleaned.push({
            id: pid,
            name: nfc(p.name) || pid,
            description: nfc(p.description),
            entries: sanitizeLoadedEntries(p.entries, pid, seenIds),
            origin: "user",
          });
        }
        state.userPacks = cleaned;
      }
      if (parsed.overrides && typeof parsed.overrides === "object") {
        state.overrides = {
          disabled_defaults: Array.isArray(parsed.overrides.disabled_defaults)
            ? parsed.overrides.disabled_defaults.map(nfc).filter(Boolean)
            : [],
          disabled_default_packs: Array.isArray(parsed.overrides.disabled_default_packs)
            ? parsed.overrides.disabled_default_packs.map(nfc).filter(Boolean)
            : [],
        };
      }
    }
  } catch {
    // Ignore corrupt localStorage
  }
}

function saveUserDataToLocalStorage(throwOnQuota = false) {
  try {
    const payload = {
      userPacks: state.userPacks,
      overrides: state.overrides,
    };
    localStorage.setItem(LOCAL_STORAGE_KEY, JSON.stringify(payload));
  } catch (err) {
    if (throwOnQuota) {
      throw new Error("Bộ nhớ trình duyệt (localStorage) đã đầy. Hãy kết nối thư mục cục bộ hoặc Export Backup JSON để lưu dữ liệu.");
    }
  }
}

async function writeJsonToDir(dirHandle, fileName, obj) {
  const fh = await dirHandle.getFileHandle(fileName, { create: true });
  const writable = await fh.createWritable();
  await writable.write(JSON.stringify(obj, null, 2) + "\n");
  await writable.close();
}

async function ensureDirWritePermission(dirHandle) {
  if (typeof dirHandle.queryPermission === "function") {
    let perm = await dirHandle.queryPermission({ mode: "readwrite" });
    if (perm !== "granted" && typeof dirHandle.requestPermission === "function") {
      perm = await dirHandle.requestPermission({ mode: "readwrite" });
    }
    if (perm !== "granted") {
      throw new Error("Không có quyền ghi vào thư mục đã chọn. Hãy chọn lại thư mục.");
    }
  }
}

async function writeAllUserDataToHandle(handle, opts = {}) {
  await ensureDirWritePermission(handle);
  const { dirtyPacks = null, writeOverrides = true } = opts || {};
  if (writeOverrides) {
    await writeJsonToDir(handle, "overrides.json", state.overrides);
  }
  const packsToWrite = dirtyPacks
    ? state.userPacks.filter((p) => dirtyPacks.has(p.id))
    : state.userPacks;
  if (packsToWrite.length > 0 || !dirtyPacks) {
    const packsDir = await handle.getDirectoryHandle("packs", { create: true });
    for (const p of packsToWrite) {
      await writeJsonToDir(packsDir, `${p.id}.json`, {
        pack_id: p.id,
        name: p.name,
        description: p.description || "",
        entries: p.entries || [],
      });
    }
  }
}

function persistStaticUserData(handleOverride = null, opts = {}) {
  const run = async () => {
    const targetHandle = handleOverride || state.dirHandle;
    if (targetHandle) {
      await writeAllUserDataToHandle(targetHandle, opts);
      saveUserDataToLocalStorage(false);
    } else {
      saveUserDataToLocalStorage(true);
    }
  };
  const next = persistChain.then(run, run);
  persistChain = next.catch(() => {});
  return next;
}

async function loadUserDataFromFolder(dirHandle) {
  let foundAny = false;
  let loadedOverrides = { disabled_defaults: [], disabled_default_packs: [] };
  try {
    const ovHandle = await dirHandle.getFileHandle("overrides.json");
    const ovFile = await ovHandle.getFile();
    const ovJson = JSON.parse(await ovFile.text());
    if (ovJson && typeof ovJson === "object") {
      loadedOverrides = {
        disabled_defaults: Array.isArray(ovJson.disabled_defaults)
          ? ovJson.disabled_defaults.map(nfc).filter(Boolean)
          : [],
        disabled_default_packs: Array.isArray(ovJson.disabled_default_packs)
          ? ovJson.disabled_default_packs.map(nfc).filter(Boolean)
          : [],
      };
      foundAny = true;
    }
  } catch {
    // No overrides.json yet
  }

  const loadedPacks = [];
  const seenPids = new Set();
  const seenIds = new Set();
  for (const rp of state.repoPacks) {
    for (const e of rp.entries || []) seenIds.add(e.id);
  }
  try {
    const packsDir = await dirHandle.getDirectoryHandle("packs");
    for await (const [name, handle] of packsDir.entries()) {
      if (handle.kind === "file" && name.endsWith(".json")) {
        try {
          const f = await handle.getFile();
          const data = JSON.parse(await f.text());
          if (!data || typeof data !== "object") continue;
          const pid = nfc(data.pack_id || name.replace(/\.json$/i, ""));
          if (isValidPackId(pid) && !isRepoPackId(pid) && !seenPids.has(pid)) {
            seenPids.add(pid);
            loadedPacks.push({
              id: pid,
              name: nfc(data.name) || pid,
              description: nfc(data.description),
              entries: sanitizeLoadedEntries(data.entries, pid, seenIds),
              origin: "user",
            });
            foundAny = true;
          }
        } catch {
          // Skip invalid file
        }
      }
    }
  } catch {
    // No packs/ directory yet
  }

  if (foundAny) {
    state.userPacks = loadedPacks;
    state.overrides = loadedOverrides;
    saveUserDataToLocalStorage(false);
  } else {
    // Empty folder: seed it with current localStorage user data
    await persistStaticUserData(dirHandle);
  }
}

function isRepoPackId(pid) {
  return state.repoPacks.some((p) => p.id === pid);
}

async function restorePersistedFolderHandle() {
  const saved = await idbGetDirHandle();
  if (!saved || typeof saved.queryPermission !== "function") return;
  try {
    const perm = await saved.queryPermission({ mode: "readwrite" });
    if (perm === "granted") {
      await loadUserDataFromFolder(saved);
      state.dirHandle = saved;
      state.pendingDirHandle = null;
    } else if (perm === "prompt") {
      state.pendingDirHandle = saved;
    } else {
      await idbClearDirHandle();
    }
  } catch {
    // Ignore stale/revoked handle
  }
}

async function initStaticRepoDb() {
  const mRes = await fetch("/db/manifest.json", { cache: "no-cache" });
  if (!mRes.ok) throw new Error("Không tải được /db/manifest.json");
  const manifest = await mRes.json();
  state.repoManifest = manifest;

  const packDefs = Array.isArray(manifest.packs) ? manifest.packs : [];
  const loaded = await Promise.all(
    packDefs.map(async (pDef) => {
      const pUrl = `/db/${String(pDef.file || `packs/${pDef.id}.json`).replace(/^\/+/, "")}`;
      const pRes = await fetch(pUrl, { cache: "no-cache" });
      if (!pRes.ok) throw new Error(`Không tải được ${pUrl}`);
      const pData = await pRes.json();
      return {
        id: nfc(pData.pack_id || pDef.id),
        name: nfc(pData.name || pDef.name),
        description: nfc(pDef.description || ""),
        entries: Array.isArray(pData.entries) ? pData.entries.map((e) => indexEntry(e)) : [],
        origin: "repo_default",
      };
    })
  );
  state.repoPacks = loaded;
  loadUserDataFromLocalStorage();
  await restorePersistedFolderHandle();
}

function getAllStaticPacks() {
  return [...state.repoPacks, ...state.userPacks];
}

function buildStaticMeta() {
  const allPacks = getAllStaticPacks();
  const docTypes = new Set();
  const allTags = new Set();
  let totalEntries = 0;
  const disabledPackSet = new Set(state.overrides.disabled_default_packs);

  const packsOut = allPacks.map((p) => {
    const pDts = new Set();
    (p.entries || []).forEach((e) => {
      (e.doc_types || []).forEach((dt) => pDts.add(dt));
      (e.tags || []).forEach((t) => allTags.add(t));
    });
    pDts.forEach((dt) => docTypes.add(dt));
    const count = (p.entries || []).length;
    totalEntries += count;
    return {
      id: p.id,
      name: p.name,
      description: p.description || "",
      count,
      doc_types: Array.from(pDts).sort(),
      origin: p.origin,
      disabled: p.origin === "repo_default" && disabledPackSet.has(p.id),
    };
  });

  return {
    schema_version: state.repoManifest?.schema_version || "2.0",
    total_entries: totalEntries,
    packs: packsOut,
    doc_types: Array.from(docTypes).sort(),
    tags: Array.from(allTags).sort(),
    statuses: [...VALID_STATUSES],
    directions: ["auto", "vi-en", "en-vi"],
    disabled_defaults: [...state.overrides.disabled_defaults],
    disabled_default_packs: [...state.overrides.disabled_default_packs],
    storage: {
      mode: "static-web",
      user_data_dir: state.dirHandle
        ? `Thư mục: ${state.dirHandle.name}`
        : "localStorage (Trình duyệt)",
      os_paths: { ...DEFAULT_OS_PATHS },
    },
  };
}

function scoreFieldIndexed(qFold, qCleanFold, qNfcLower, qTokens, tFold, tCleanFold, tNfcLower, tTokens) {
  if (!tFold && !tCleanFold) return null;
  if (tFold === qFold) {
    return [4, tNfcLower === qNfcLower ? 1.0 : 0.5];
  }
  if (qCleanFold && tCleanFold === qCleanFold) {
    return [4, 0.0];
  }
  if (tFold.startsWith(qFold) || (qCleanFold && tCleanFold.startsWith(qCleanFold))) {
    return [3, -tFold.length];
  }
  if (qTokens.length > 0 && qTokens.every((t) => tTokens.has(t))) {
    return [2, -tFold.length];
  }
  if (tFold.includes(qFold) || (qCleanFold && tCleanFold.includes(qCleanFold))) {
    return [1, -tFold.length];
  }
  return null;
}

function compareScorePair(a, b) {
  if (a[0] !== b[0]) return a[0] - b[0];
  return a[1] - b[1];
}

function compareSortKeys(a, b) {
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] < b[i]) return -1;
    if (a[i] > b[i]) return 1;
  }
  return 0;
}

function staticSearch({ q = "", dir = "auto", doc_type = "", pack = "", status = "", tag = "", include_disabled = false, limit = 250 }) {
  const qClean = nfc(q);
  const qFold = foldText(qClean);
  const qCleanFold = cleanFoldText(qClean);
  const qNfcLower = qClean.toLowerCase();
  const qTokens = tokenize(qFold);
  const dtFilter = nfc(doc_type);
  const packFilter = nfc(pack);
  const statusFilter = nfc(status);
  const tagFilter = normalizeTags([tag])[0] || "";
  const diacriticsInQ = hasVietnameseDiacritics(qClean);

  const disabledEntries = new Set(state.overrides.disabled_defaults);
  const disabledPacks = new Set(state.overrides.disabled_default_packs);

  const scored = [];
  for (const p of getAllStaticPacks()) {
    if (packFilter && p.id !== packFilter) continue;
    const isRepo = p.origin === "repo_default";
    const packDisabled = isRepo && disabledPacks.has(p.id);

    for (const entry of p.entries || []) {
      const isDisabled = isRepo && (packDisabled || disabledEntries.has(entry.id));
      if (!include_disabled && isDisabled) continue;
      if (dtFilter && !(entry.doc_types || []).includes(dtFilter)) continue;
      if (statusFilter && entry.status !== statusFilter) continue;
      if (tagFilter && !(entry.tags || []).includes(tagFilter)) continue;

      const idx = entry._idx || indexEntry(entry)._idx;

      if (!qFold) {
        const item = {
          ...entry,
          pack_id: p.id,
          pack_name: p.name,
          origin: p.origin,
          disabled: isDisabled,
          matched_side: dir !== "en-vi" ? "vi" : "en",
          match_type: "all",
        };
        const sortKey = [
          -(STATUS_RANK[entry.status] || 0),
          idx.viFold,
          entry.id,
        ];
        scored.push([sortKey, item]);
        continue;
      }

      const viScore = dir === "auto" || dir === "vi-en"
        ? scoreFieldIndexed(qFold, qCleanFold, qNfcLower, qTokens, idx.viFold, idx.viClean, idx.viNfcLower, idx.viTokens)
        : null;
      const enScore = dir === "auto" || dir === "en-vi"
        ? scoreFieldIndexed(qFold, qCleanFold, qNfcLower, qTokens, idx.enFold, idx.enClean, idx.enNfcLower, idx.enTokens)
        : null;

      if (!viScore && !enScore) continue;

      let bestScore;
      let matchedSide;
      if (viScore && enScore) {
        const viBetter = viScore[0] > enScore[0] || (
          viScore[0] === enScore[0] && (diacriticsInQ || viScore[1] >= enScore[1])
        );
        if (viBetter) {
          bestScore = viScore;
          matchedSide = "vi";
        } else {
          bestScore = enScore;
          matchedSide = "en";
        }
      } else if (viScore) {
        bestScore = viScore;
        matchedSide = "vi";
      } else {
        bestScore = enScore;
        matchedSide = "en";
      }

      const [tier, subscore] = bestScore;
      const matchLabel = { 4: "exact", 3: "prefix", 2: "token", 1: "substring" }[tier];
      const item = {
        ...entry,
        pack_id: p.id,
        pack_name: p.name,
        origin: p.origin,
        disabled: isDisabled,
        matched_side: matchedSide,
        match_type: matchLabel,
      };
      const sortKey = [
        -tier,
        -subscore,
        -(STATUS_RANK[entry.status] || 0),
        idx.viFold,
        entry.id,
      ];
      scored.push([sortKey, item]);
    }
  }

  scored.sort((a, b) => compareSortKeys(a[0], b[0]));
  const total = scored.length;
  const capped = Math.max(1, Math.min(limit, 5000));
  return {
    query: qClean,
    direction: dir,
    total,
    results: scored.slice(0, capped).map((pair) => pair[1]),
  };
}

function staticAllIdsSet() {
  const ids = new Set();
  for (const p of getAllStaticPacks()) {
    for (const e of p.entries || []) ids.add(e.id);
  }
  return ids;
}

function normalizeOccurrencesStatic(raw) {
  if (!Array.isArray(raw) || raw.length === 0) return undefined;
  const out = [];
  const seen = new Set();
  for (const occ of raw) {
    if (!occ || typeof occ !== "object") continue;
    const st = nfc(occ.status || "corpus");
    if (!VALID_STATUSES.includes(st)) {
      throw new Error(`status occurrence không hợp lệ: ${st}`);
    }
    const norm = {
      doc_types: normalizeDocTypes(occ.doc_types),
      form_variant: nfc(occ.form_variant),
      form_code: nfc(occ.form_code),
      doc_year: nfc(occ.doc_year),
      status: st,
      source: nfc(occ.source),
      notes: nfc(occ.notes),
    };
    const key = `${norm.doc_types.join("\x1f")}\x1e${norm.form_variant}\x1e${norm.form_code}\x1e${norm.doc_year}\x1e${norm.status}\x1e${norm.source}\x1e${norm.notes}`;
    if (!seen.has(key)) {
      seen.add(key);
      out.push(norm);
    }
  }
  return out.length ? out : undefined;
}

function normalizeStaticEntry(payload, packId, existingIds) {
  if (!payload || typeof payload !== "object") {
    throw new Error("Mục từ phải là đối tượng JSON hợp lệ.");
  }
  const vi = nfc(payload.vi);
  const en = nfc(payload.en);
  if (!vi || !en) throw new Error("Cả 'vi' và 'en' đều bắt buộc.");

  let dirOrigin = nfc(payload.direction_origin || "vi->en");
  if (dirOrigin === "vi-en") dirOrigin = "vi->en";
  if (dirOrigin === "en-vi") dirOrigin = "en->vi";
  if (!VALID_DIRECTIONS.includes(dirOrigin)) {
    throw new Error(`direction_origin không hợp lệ: ${dirOrigin}`);
  }

  const status = nfc(payload.status || "corpus");
  if (!VALID_STATUSES.includes(status)) {
    throw new Error(`status không hợp lệ: ${status}`);
  }

  let id = nfc(payload.id);
  if (!id) {
    id = slugifyId(packId, vi || en, existingIds || new Set());
  } else if (!ENTRY_ID_RE.test(id) || id.includes("..")) {
    throw new Error("ID mục từ không hợp lệ (không chứa khoảng trắng, '..' hoặc / \\).");
  }

  return indexEntry({
    id,
    vi,
    en,
    doc_types: normalizeDocTypes(payload.doc_types),
    tags: normalizeTags(payload.tags),
    form_variant: nfc(payload.form_variant),
    doc_year: nfc(payload.doc_year),
    form_code: nfc(payload.form_code),
    direction_origin: dirOrigin,
    status,
    occurrences: normalizeOccurrencesStatic(payload.occurrences),
    notes: nfc(payload.notes),
    source: nfc(payload.source),
  });
}

function hasActivePairConflict(vi, en, excludeId = "") {
  const targetVi = nfc(vi).toLowerCase();
  const targetEn = nfc(en).toLowerCase();
  const disabledEntries = new Set(state.overrides.disabled_defaults);
  const disabledPacks = new Set(state.overrides.disabled_default_packs);

  for (const p of state.userPacks) {
    for (const e of p.entries || []) {
      if (excludeId && e.id === excludeId) continue;
      if (nfc(e.vi).toLowerCase() === targetVi && nfc(e.en).toLowerCase() === targetEn) {
        return true;
      }
    }
  }
  for (const p of state.repoPacks) {
    if (disabledPacks.has(p.id)) continue;
    for (const e of p.entries || []) {
      if (disabledEntries.has(e.id)) continue;
      if (nfc(e.vi).toLowerCase() === targetVi && nfc(e.en).toLowerCase() === targetEn) {
        return true;
      }
    }
  }
  return false;
}

function ensureUserPack(pid, name = "") {
  let pack = state.userPacks.find((p) => p.id === pid);
  if (!pack) {
    pack = {
      id: pid,
      name: name || (pid === "user_custom" ? "Mục từ cá nhân" : pid),
      description: pid === "user_custom" ? "Mục từ do người dùng thêm hoặc nhân bản" : "",
      entries: [],
      origin: "user",
    };
    state.userPacks.push(pack);
  }
  return pack;
}

async function staticCreateEntry(payload) {
  let pid = nfc(payload.pack_id) || "user_custom";
  if (isRepoPackId(pid)) pid = "user_custom";
  if (!isValidPackId(pid)) throw new Error(`pack_id không hợp lệ: ${pid}`);

  const existingIds = staticAllIdsSet();
  const entry = normalizeStaticEntry(payload, pid, existingIds);
  if (existingIds.has(entry.id)) {
    throw new Error(`ID '${entry.id}' đã tồn tại.`);
  }
  if (hasActivePairConflict(entry.vi, entry.en)) {
    throw new Error("Cặp (vi, en) này đã tồn tại trong từ điển. Hãy tắt mục mặc định trước nếu muốn tạo bản ghi đè cá nhân.");
  }

  const snap = snapshotStaticUserData();
  const pack = ensureUserPack(pid);
  pack.entries.push(entry);
  try {
    await persistStaticUserData(null, { dirtyPacks: new Set([pid]), writeOverrides: false });
  } catch (err) {
    restoreStaticUserData(snap);
    throw err;
  }
  return entry;
}

async function staticUpdateEntry(entryId, payload) {
  const eid = nfc(entryId);
  for (const p of state.repoPacks) {
    if ((p.entries || []).some((e) => e.id === eid)) {
      throw new Error("Mục mặc định (repo_default) chỉ đọc. Hãy dùng 'Tắt mặc định' hoặc 'Nhân bản để sửa'.");
    }
  }

  let foundPack = null;
  let foundIdx = -1;
  for (const p of state.userPacks) {
    const idx = (p.entries || []).findIndex((e) => e.id === eid);
    if (idx !== -1) {
      foundPack = p;
      foundIdx = idx;
      break;
    }
  }
  if (!foundPack) throw new Error(`Không tìm thấy mục từ cá nhân '${eid}'.`);

  let newPid = nfc(payload.pack_id) || foundPack.id;
  if (isRepoPackId(newPid)) newPid = foundPack.id;
  if (!isValidPackId(newPid)) throw new Error(`pack_id không hợp lệ: ${newPid}`);

  const oldEntry = foundPack.entries[foundIdx];
  const updated = normalizeStaticEntry({ ...oldEntry, ...payload, id: eid }, newPid);
  if (hasActivePairConflict(updated.vi, updated.en, eid)) {
    throw new Error("Cặp (vi, en) này đã tồn tại trong từ điển.");
  }

  const snap = snapshotStaticUserData();
  if (newPid === foundPack.id) {
    foundPack.entries[foundIdx] = updated;
  } else {
    foundPack.entries.splice(foundIdx, 1);
    const dest = ensureUserPack(newPid);
    dest.entries.push(updated);
  }
  try {
    await persistStaticUserData(null, { dirtyPacks: new Set([foundPack.id, newPid]), writeOverrides: false });
  } catch (err) {
    restoreStaticUserData(snap);
    throw err;
  }
  return updated;
}

async function staticDeleteEntry(entryId) {
  const eid = nfc(entryId);
  for (const p of state.repoPacks) {
    if ((p.entries || []).some((e) => e.id === eid)) {
      throw new Error("Không thể xoá mục mặc định (repo_default). Hãy dùng 'Tắt mặc định'.");
    }
  }
  for (const p of state.userPacks) {
    const idx = (p.entries || []).findIndex((e) => e.id === eid);
    if (idx !== -1) {
      const snap = snapshotStaticUserData();
      p.entries.splice(idx, 1);
      try {
        await persistStaticUserData(null, { dirtyPacks: new Set([p.id]), writeOverrides: false });
      } catch (err) {
        restoreStaticUserData(snap);
        throw err;
      }
      return;
    }
  }
  throw new Error(`Không tìm thấy mục từ '${eid}'.`);
}

async function staticToggleDefault(body) {
  const snap = snapshotStaticUserData();
  if (body.reset_all) {
    state.overrides.disabled_defaults = [];
    state.overrides.disabled_default_packs = [];
  } else if (body.entry_id) {
    const eid = nfc(body.entry_id);
    const set = new Set(state.overrides.disabled_defaults);
    if (body.disabled) set.add(eid);
    else set.delete(eid);
    state.overrides.disabled_defaults = Array.from(set);
  } else if (body.pack_id) {
    const pid = nfc(body.pack_id);
    const set = new Set(state.overrides.disabled_default_packs);
    if (body.disabled) set.add(pid);
    else set.delete(pid);
    state.overrides.disabled_default_packs = Array.from(set);
  }
  try {
    await persistStaticUserData(null, { dirtyPacks: new Set(), writeOverrides: true });
  } catch (err) {
    restoreStaticUserData(snap);
    throw err;
  }
  return { ...state.overrides };
}

// --- CSV & JSON Export/Import Helpers for Static Web Mode ---

function csvEscape(val) {
  let s = String(val ?? "");
  if (s && /^[=+\-@\t\r]/.test(s)) {
    s = "'" + s;
  }
  if (s.includes('"') || s.includes(",") || s.includes("\n") || s.includes("\r")) {
    return `"${s.replace(/"/g, '""')}"`;
  }
  return s;
}

function csvUnescapeCell(val) {
  if (typeof val === "string" && val.length >= 2 && val[0] === "'" && /^[=+\-@\t\r]/.test(val[1])) {
    return val.slice(1);
  }
  return val;
}

function entriesToCsv(entriesWithPack) {
  const lines = [CSV_COLUMNS.join(",")];
  for (const { pack_id, entry } of entriesWithPack) {
    const row = [
      entry.id,
      pack_id,
      entry.vi,
      entry.en,
      (entry.doc_types || []).join("|"),
      (entry.tags || []).join("|"),
      entry.form_variant || "",
      entry.doc_year || "",
      entry.form_code || "",
      entry.direction_origin || "vi->en",
      entry.status || "corpus",
      entry.notes || "",
      entry.source || "",
    ].map(csvEscape);
    lines.push(row.join(","));
  }
  return "\uFEFF" + lines.join("\r\n") + "\r\n";
}

function parseCsv(text) {
  const clean = String(text || "").replace(/^\uFEFF/, "");
  const rows = [];
  let row = [];
  let field = "";
  let inQuotes = false;

  for (let i = 0; i < clean.length; i += 1) {
    const ch = clean[i];
    if (inQuotes) {
      if (ch === '"') {
        if (clean[i + 1] === '"') {
          field += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
    } else if (ch === '"' && field.length === 0) {
      inQuotes = true;
    } else if (ch === ",") {
      row.push(field);
      field = "";
    } else if (ch === "\r" || ch === "\n") {
      if (ch === "\r" && clean[i + 1] === "\n") i += 1;
      row.push(field);
      if (row.some((c) => c.trim() !== "")) rows.push(row);
      row = [];
      field = "";
    } else {
      field += ch;
    }
  }
  if (inQuotes) {
    throw new Error("Tệp CSV lỗi cú pháp: dấu ngoặc kép chưa được đóng.");
  }
  if (field.length > 0 || row.length > 0) {
    row.push(field);
    if (row.some((c) => c.trim() !== "")) rows.push(row);
  }
  if (rows.length < 2) return [];
  const headers = rows[0].map((h) => nfc(h));
  return rows.slice(1).map((cols) => {
    const obj = Object.create(null);
    headers.forEach((h, idx) => {
      if (!h || FORBIDDEN_KEYS.has(h)) return;
      obj[h] = cols[idx] !== undefined ? csvUnescapeCell(cols[idx]) : "";
    });
    return obj;
  });
}

function downloadBlob(filename, content, mime) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function staticExport(format, pack) {
  const allPacks = getAllStaticPacks();
  let selectedPacks;
  if (pack === "all") {
    selectedPacks = allPacks;
  } else if (pack === "user") {
    selectedPacks = state.userPacks;
  } else {
    selectedPacks = allPacks.filter((p) => p.id === pack);
  }

  if (format === "json") {
    let payload;
    if (pack === "all" || pack === "user") {
      payload = {
        schema_version: state.repoManifest?.schema_version || "1.0",
        packs: selectedPacks.map((p) => ({
          pack_id: p.id,
          name: p.name,
          description: p.description || "",
          entries: p.entries || [],
        })),
        overrides: { ...state.overrides },
      };
    } else if (selectedPacks.length === 1) {
      const p = selectedPacks[0];
      payload = {
        pack_id: p.id,
        name: p.name,
        description: p.description || "",
        entries: p.entries || [],
      };
    } else {
      payload = { schema_version: "1.0", packs: [] };
    }
    downloadBlob(
      `lexiseal-${pack}.json`,
      JSON.stringify(payload, null, 2) + "\n",
      "application/json;charset=utf-8"
    );
  } else {
    const flat = [];
    for (const p of selectedPacks) {
      for (const e of p.entries || []) {
        flat.push({ pack_id: p.id, entry: e });
      }
    }
    downloadBlob(
      `lexiseal-${pack}.csv`,
      entriesToCsv(flat),
      "text/csv;charset=utf-8"
    );
  }
}

function mergeStaticEntries(prev, norm, isIdMatch) {
  const mergedDocTypes = normalizeDocTypes([...(prev.doc_types || []), ...(norm.doc_types || [])]);
  const mergedTags = normalizeTags([...(prev.tags || []), ...(norm.tags || [])]);
  const mergedOcc = normalizeOccurrencesStatic([...(prev.occurrences || []), ...(norm.occurrences || [])]);
  const mergedStatus = (STATUS_RANK[norm.status] || 0) > (STATUS_RANK[prev.status] || 0)
    ? norm.status
    : prev.status;
  return indexEntry({
    ...prev,
    id: prev.id,
    vi: isIdMatch && norm.vi ? norm.vi : prev.vi,
    en: isIdMatch && norm.en ? norm.en : prev.en,
    direction_origin: norm.direction_origin || prev.direction_origin,
    doc_types: mergedDocTypes,
    tags: mergedTags,
    status: mergedStatus,
    form_variant: norm.form_variant || prev.form_variant,
    doc_year: norm.doc_year || prev.doc_year,
    form_code: norm.form_code || prev.form_code,
    notes: norm.notes || prev.notes,
    source: norm.source || prev.source,
    occurrences: mergedOcc,
  });
}

async function staticImport({ format, mode, pack_id, content }) {
  if (typeof content === "string" && content.length > MAX_IMPORT_BYTES) {
    throw new Error("Tệp import vượt quá giới hạn 10 MB.");
  }
  if (mode !== "merge" && mode !== "replace") {
    throw new Error("Chế độ import phải là 'merge' hoặc 'replace'.");
  }
  if (format !== "json" && format !== "csv") {
    throw new Error("Định dạng import phải là 'json' hoặc 'csv'.");
  }

  let incomingPacks = [];
  let incomingOverrides = null;

  if (format === "json") {
    const cleanJson = String(content || "").replace(/^\uFEFF/, "");
    const parsed = JSON.parse(cleanJson);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("Định dạng JSON không hợp lệ (cần đối tượng chứa 'packs' hoặc 'entries').");
    }
    if (parsed.overrides && typeof parsed.overrides === "object") {
      incomingOverrides = parsed.overrides;
    }
    if (Array.isArray(parsed.packs)) {
      incomingPacks = parsed.packs.map((p) => {
        if (!p || typeof p !== "object") throw new Error("Gói dữ liệu trong 'packs' không hợp lệ.");
        const pid = nfc(p.pack_id || p.id);
        if (!isValidPackId(pid)) {
          throw new Error(`pack_id không hợp lệ: '${pid}'.`);
        }
        return {
          id: pid,
          name: nfc(p.name),
          description: nfc(p.description),
          entries: Array.isArray(p.entries) ? p.entries : [],
        };
      });
    } else if (Array.isArray(parsed.entries)) {
      const pid = nfc(pack_id || parsed.pack_id || parsed.id || "user_custom");
      if (!isValidPackId(pid)) {
        throw new Error(`pack_id không hợp lệ: '${pid}'.`);
      }
      incomingPacks = [{
        id: pid,
        name: nfc(parsed.name || pid),
        description: nfc(parsed.description),
        entries: parsed.entries,
      }];
    } else if (!incomingOverrides) {
      throw new Error("Định dạng JSON không hợp lệ (cần 'packs' hoặc 'entries').");
    }
  } else {
    const rows = parseCsv(content);
    if (!rows.length) throw new Error("Tệp CSV trống hoặc không hợp lệ.");
    const byPack = new Map();
    for (const r of rows) {
      const pid = nfc(r.pack_id || pack_id || "user_custom");
      if (!isValidPackId(pid)) {
        throw new Error(`pack_id không hợp lệ trong CSV: '${pid}'.`);
      }
      if (!byPack.has(pid)) byPack.set(pid, []);
      const rowCopy = { ...r };
      if (typeof rowCopy.doc_types === "string") {
        rowCopy.doc_types = rowCopy.doc_types.split("|").map((x) => nfc(x)).filter(Boolean);
      }
      byPack.get(pid).push(rowCopy);
    }
    incomingPacks = Array.from(byPack.entries()).map(([id, entries]) => ({
      id,
      name: id,
      description: "",
      entries,
    }));
  }

  // Stage all mutations on a snapshot so validation/persistence errors never corrupt state.
  const prevSnap = snapshotStaticUserData();
  const staged = snapshotStaticUserData();
  const ensureStagedPack = (pid, name = "") => {
    let pack = staged.userPacks.find((p) => p.id === pid);
    if (!pack) {
      pack = {
        id: pid,
        name: name || (pid === "user_custom" ? "Mục từ cá nhân" : pid),
        description: pid === "user_custom" ? "Mục từ do người dùng thêm hoặc nhân bản" : "",
        entries: [],
        origin: "user",
      };
      staged.userPacks.push(pack);
    } else if (name && name !== pid && pack.name === pid) {
      pack.name = name;
    }
    return pack;
  };

  const stagedById = new Map();
  for (const p of state.repoPacks) {
    for (const e of p.entries || []) {
      stagedById.set(e.id, { packId: p.id, origin: "repo_default", entry: e });
    }
  }
  for (const p of staged.userPacks) {
    for (const e of p.entries || []) {
      stagedById.set(e.id, { packId: p.id, origin: "user", entry: e });
    }
  }

  if (incomingOverrides) {
    if (mode === "replace") {
      staged.overrides.disabled_defaults = [];
      staged.overrides.disabled_default_packs = [];
    }
    if (Array.isArray(incomingOverrides.disabled_defaults)) {
      const s = new Set(staged.overrides.disabled_defaults);
      incomingOverrides.disabled_defaults.map(nfc).filter(Boolean).forEach((id) => s.add(id));
      staged.overrides.disabled_defaults = Array.from(s);
    }
    if (Array.isArray(incomingOverrides.disabled_default_packs)) {
      const s = new Set(staged.overrides.disabled_default_packs);
      incomingOverrides.disabled_default_packs.map(nfc).filter(Boolean).forEach((id) => s.add(id));
      staged.overrides.disabled_default_packs = Array.from(s);
    }
  }

  const disabledRepoEntries = new Set(staged.overrides.disabled_defaults || []);
  const disabledRepoPacks = new Set(staged.overrides.disabled_default_packs || []);

  const findStagedActivePair = (vi, en, excludeId = "") => {
    const vKey = nfc(vi).toLowerCase();
    const eKey = nfc(en).toLowerCase();
    for (const [eid, ref] of stagedById.entries()) {
      if (excludeId && eid === excludeId) continue;
      if (ref.origin === "repo_default" && (disabledRepoPacks.has(ref.packId) || disabledRepoEntries.has(eid))) {
        continue;
      }
      if (nfc(ref.entry.vi).toLowerCase() === vKey && nfc(ref.entry.en).toLowerCase() === eKey) {
        return { id: eid, ...ref };
      }
    }
    return null;
  };

  let added = 0;
  let updated = 0;
  let skipped = 0;
  const touchedPacks = new Set();
  const clearedPacks = new Set();

  if (mode === "replace") {
    for (const inc of incomingPacks) {
      if (isRepoPackId(inc.id)) continue;
      const dest = ensureStagedPack(inc.id, inc.name);
      if (!clearedPacks.has(inc.id)) {
        for (const old of dest.entries) stagedById.delete(old.id);
        dest.entries = [];
        clearedPacks.add(inc.id);
        touchedPacks.add(inc.id);
      }
    }
  }

  for (const inc of incomingPacks) {
    const isRepo = isRepoPackId(inc.id);
    const targetPid = isRepo ? "user_custom" : inc.id;
    const destName = isRepo ? "" : inc.name;
    if (!isRepo) {
      ensureStagedPack(targetPid, destName);
      touchedPacks.add(targetPid);
    }

    const existingIds = new Set(stagedById.keys());
    for (const rawEntry of inc.entries) {
      const norm = normalizeStaticEntry(rawEntry, targetPid, existingIds);
      existingIds.add(norm.id);

      const idMatch = stagedById.get(norm.id);
      if (idMatch) {
        if (idMatch.origin === "repo_default") {
          skipped += 1;
          continue;
        }
        if (idMatch.packId !== targetPid) {
          throw new Error(`ID mục từ '${norm.id}' đã tồn tại trong gói '${idMatch.packId}'.`);
        }
        const merged = mergeStaticEntries(idMatch.entry, norm, true);
        const pairConflict = findStagedActivePair(merged.vi, merged.en, norm.id);
        if (pairConflict) {
          throw new Error(`Cặp (${merged.vi}, ${merged.en}) đã tồn tại ở mục từ '${pairConflict.id}'.`);
        }
        const dest = ensureStagedPack(targetPid, destName);
        const idx = dest.entries.findIndex((e) => e.id === norm.id);
        if (idx !== -1) dest.entries[idx] = merged;
        stagedById.set(norm.id, { packId: targetPid, origin: "user", entry: merged });
        updated += 1;
        touchedPacks.add(targetPid);
        continue;
      }

      const pairMatch = findStagedActivePair(norm.vi, norm.en);
      if (pairMatch) {
        if (pairMatch.origin === "repo_default" || pairMatch.packId !== targetPid) {
          skipped += 1;
          continue;
        }
        const merged = mergeStaticEntries(pairMatch.entry, norm, false);
        const dest = ensureStagedPack(targetPid, destName);
        const idx = dest.entries.findIndex((e) => e.id === pairMatch.id);
        if (idx !== -1) dest.entries[idx] = merged;
        stagedById.set(pairMatch.id, { packId: targetPid, origin: "user", entry: merged });
        updated += 1;
        touchedPacks.add(targetPid);
        continue;
      }

      const dest = ensureStagedPack(targetPid, destName);
      dest.entries.push(norm);
      stagedById.set(norm.id, { packId: targetPid, origin: "user", entry: norm });
      added += 1;
      touchedPacks.add(targetPid);
    }
  }

  restoreStaticUserData(staged);
  try {
    await persistStaticUserData(null, {
      dirtyPacks: touchedPacks,
      writeOverrides: Boolean(incomingOverrides),
    });
  } catch (err) {
    restoreStaticUserData(prevSnap);
    throw err;
  }
  const totalEntries = getAllStaticPacks().reduce((acc, p) => acc + (p.entries || []).length, 0);
  return { added, updated, skipped, total_entries: totalEntries };
}

// --- UI Data Loading & Rendering ---

async function loadMeta() {
  const meta = state.mode === "local" ? await api("/api/meta") : buildStaticMeta();
  state.meta = meta;

  const versionMeta = document.querySelector('meta[name="lexiseal-version"]');
  const deployedVersion = (versionMeta && versionMeta.content) || meta.app_version || "";
  if (deployedVersion) {
    el("statsLine").textContent = `Phiên bản ${deployedVersion}`;
  }

  const fillSelect = (selectEl, firstLabel, items, getVal, getLabel) => {
    const prev = selectEl.value;
    selectEl.innerHTML = firstLabel ? `<option value="">${firstLabel}</option>` : "";
    items.forEach((item) => {
      const opt = document.createElement("option");
      opt.value = getVal(item);
      opt.textContent = getLabel(item);
      selectEl.appendChild(opt);
    });
    if (prev && Array.from(selectEl.options).some((o) => o.value === prev)) {
      selectEl.value = prev;
    }
  };

  fillSelect(el("filterDocType"), "Tất cả loại văn bản", meta.doc_types || [], (d) => d, (d) => d);
  fillSelect(el("filterPack"), "Tất cả gói", meta.packs || [], (p) => p.id, (p) => `${p.name} (${p.count})`);
  fillSelect(el("filterStatus"), "Tất cả trạng thái", meta.statuses || [], (s) => s, (s) => STATUS_LABELS[s] || s);
  fillSelect(el("filterTag"), "Tất cả thẻ", meta.tags || [], (t) => t, (t) => `#${t}`);

  // User-writable packs for Entry Modal (repo defaults are immutable)
  const userPacks = meta.packs.filter((p) => p.origin === "user");
  const writablePacks = userPacks.some((p) => p.id === "user_custom")
    ? userPacks
    : [{ id: "user_custom", name: "Mục từ cá nhân (user_custom)" }, ...userPacks];
  fillSelect(el("fPack"), null, writablePacks, (p) => p.id, (p) => p.name);

  // IO pack selector: All, User, and individual packs
  const ioSel = el("ioPack");
  const prevIo = ioSel.value;
  ioSel.innerHTML = `<option value="all">Tất cả các gói (Bundle)</option><option value="user">Chỉ dữ liệu cá nhân (user)</option>`;
  meta.packs.forEach((p) => {
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = `${p.name} (${p.count})`;
    ioSel.appendChild(opt);
  });
  if (prevIo && Array.from(ioSel.options).some((o) => o.value === prevIo)) {
    ioSel.value = prevIo;
  }

  renderStorageModalState();
}

async function runSearch(keepLimit = false) {
  if (keepLimit !== true) {
    state.limit = PAGE_SIZE;
  }
  const seq = ++state.searchSeq;
  if (state.searchAbort) {
    state.searchAbort.abort();
    state.searchAbort = null;
  }

  const q = el("searchInput").value.trim();
  el("btnClear").classList.toggle("visible", q.length > 0);
  const includeDisabled = el("chkIncludeDisabled").checked;

  let data;
  try {
    if (state.mode === "local") {
      const controller = new AbortController();
      state.searchAbort = controller;
      const params = new URLSearchParams({
        q,
        dir: state.dir,
        doc_type: el("filterDocType").value,
        pack: el("filterPack").value,
        status: el("filterStatus").value,
        tag: el("filterTag").value,
        include_disabled: includeDisabled ? "true" : "false",
        limit: String(state.limit),
      });
      data = await api(`/api/search?${params.toString()}`, { signal: controller.signal });
    } else {
      data = staticSearch({
        q,
        dir: state.dir,
        doc_type: el("filterDocType").value,
        pack: el("filterPack").value,
        status: el("filterStatus").value,
        tag: el("filterTag").value,
        include_disabled: includeDisabled,
        limit: state.limit,
      });
    }
  } catch (err) {
    if (err && err.name === "AbortError") return;
    if (seq !== state.searchSeq) return;
    el("resultSummary").textContent = `Lỗi tra cứu: ${err.message || "Không thể kết nối máy chủ."}`;
    return;
  }

  if (seq !== state.searchSeq) return;
  state.results = data.results;
  state.totalResults = data.total;
  const shown = data.results.length;
  el("resultSummary").textContent = q
    ? `Tìm thấy ${data.total} kết quả cho "${q}"${data.total > shown ? ` (hiển thị ${shown})` : ""}`
    : `Hiển thị ${shown} / ${data.total} mục từ`;
  renderResults();
}

function renderVariantRow(item) {
  const isEnSource = item.matched_side === "en";
  const srcLabel = isEnSource ? "Tiếng Anh (Nguồn)" : "Tiếng Việt (Nguồn)";
  const dstLabel = isEnSource ? "Tiếng Việt (Đích)" : "Tiếng Anh (Đích)";
  const srcText = isEnSource ? item.en : item.vi;
  const dstText = isEnSource ? item.vi : item.en;
  const isDefault = (item.origin || "repo_default") === "repo_default";

  const dtBadges = (item.doc_types || [])
    .map((d) => `<span class="badge badge-dt">${escapeHtml(d)}</span>`)
    .join("");
  const tagBadges = (item.tags || [])
    .map((t) => `<span class="badge badge-tag">#${escapeHtml(t)}</span>`)
    .join("");
  const safeStatus = VALID_STATUSES.includes(item.status) ? item.status : "corpus";
  const statusBadge = `<span class="badge badge-${safeStatus}">${escapeHtml(STATUS_LABELS[safeStatus] || safeStatus)}</span>`;
  const originBadge = isDefault
    ? `<span class="badge badge-origin-default">Mặc định</span>`
    : `<span class="badge badge-origin-user">Cá nhân</span>`;
  const disabledBadge = item.disabled
    ? `<span class="badge badge-disabled">Đã tắt</span>`
    : "";
  const variantBadge = item.form_variant
    ? `<span class="badge">${escapeHtml(item.form_variant)}</span>`
    : "";
  const codeBadge = item.form_code
    ? `<span class="badge badge-code">Mã: ${escapeHtml(item.form_code)}</span>`
    : "";
  const yearBadge = item.doc_year
    ? `<span class="badge badge-year">Năm: ${escapeHtml(item.doc_year)}</span>`
    : "";
  const packBadge = `<span class="badge">${escapeHtml(item.pack_name || item.pack_id)}</span>`;

  const occList = Array.isArray(item.occurrences)
    ? item.occurrences.filter((occ) => occ && typeof occ === "object")
    : [];
  const occHtml = occList.length > 1
    ? `
      <details class="occurrences-details">
        <summary>Áp dụng cho ${occList.length} biểu mẫu ▾</summary>
        <div class="occurrences-list">
          ${occList.map((occ) => {
            const oDts = (occ.doc_types || []).map((d) => `<span class="badge badge-dt">${escapeHtml(d)}</span>`).join("");
            const oVar = occ.form_variant ? `<span class="badge">${escapeHtml(occ.form_variant)}</span>` : "";
            const oCode = occ.form_code ? `<span class="badge badge-code">Mã: ${escapeHtml(occ.form_code)}</span>` : "";
            const oYear = occ.doc_year ? `<span class="badge badge-year">Năm: ${escapeHtml(occ.doc_year)}</span>` : "";
            const oSafeStatus = occ.status && VALID_STATUSES.includes(occ.status) ? occ.status : "";
            const oStatus = oSafeStatus ? `<span class="badge badge-${oSafeStatus}">${escapeHtml(STATUS_LABELS[oSafeStatus] || oSafeStatus)}</span>` : "";
            return `<div class="occurrence-item">${oDts}${oVar}${oCode}${oYear}${oStatus}</div>`;
          }).join("")}
        </div>
      </details>`
    : "";

  const actionsHtml = isDefault
    ? `
      <button class="btn btn-sm ${item.disabled ? "btn-primary" : "btn-accent"} toggle-default-btn" data-id="${escapeHtml(item.id)}" data-disabled="${item.disabled ? "1" : "0"}">
        ${item.disabled ? "Bật lại" : "Tắt mặc định"}
      </button>
      <button class="btn btn-sm clone-btn" data-id="${escapeHtml(item.id)}">Nhân bản để sửa</button>
    `
    : `
      <button class="btn btn-sm edit-btn" data-id="${escapeHtml(item.id)}">Sửa</button>
      <button class="btn btn-sm btn-danger del-btn" data-id="${escapeHtml(item.id)}">Xoá</button>
    `;

  return `
    <div class="variant-row ${item.disabled ? "is-disabled" : ""}">
      <div class="pair-grid">
        <div>
          <div class="lang-label">${srcLabel}</div>
          <div class="phrase-text">${escapeHtml(srcText)}</div>
        </div>
        <div>
          <div class="lang-label">${dstLabel}</div>
          <div class="target-box">
            <span class="phrase-text">${escapeHtml(dstText)}</span>
            <button class="btn btn-sm copy-btn" data-copy="${escapeHtml(dstText)}">Copy</button>
          </div>
        </div>
      </div>
      ${item.notes || item.source ? `<div class="notes-line">${item.notes ? escapeHtml(item.notes) : ""}${item.notes && item.source ? " · " : ""}${item.source ? `Nguồn: ${escapeHtml(item.source)}` : ""}</div>` : ""}
      ${occHtml}
      <div class="meta-row">
        <div class="badges">${originBadge}${disabledBadge}${statusBadge}${variantBadge}${codeBadge}${yearBadge}${dtBadges}${tagBadges}${packBadge}</div>
        <div class="row-actions">${actionsHtml}</div>
      </div>
    </div>`;
}

function hasActiveSearchOrFilters() {
  return Boolean(
    el("searchInput").value.trim() ||
    el("filterDocType").value ||
    el("filterPack").value ||
    el("filterStatus").value ||
    el("filterTag").value
  );
}

function renderResults() {
  const container = el("resultsContainer");
  if (!state.results.length) {
    const resetBtn = hasActiveSearchOrFilters()
      ? `<div class="empty-state-actions"><button type="button" class="btn btn-sm" id="btnResetFilters">Đặt lại bộ lọc</button></div>`
      : "";
    container.innerHTML = `<div class="empty-state"><div>Không tìm thấy mục từ phù hợp. Thử bỏ dấu, đổi bộ lọc hoặc bật "Hiện mục mặc định đã tắt".</div>${resetBtn}</div>`;
    return;
  }

  const remaining = Math.max(0, state.totalResults - state.results.length);
  const loadMoreHtml = remaining > 0 && state.results.length < 5000
    ? `<div class="load-more-wrap"><button type="button" class="btn" id="btnLoadMore">Xem thêm (còn ${remaining} mục từ)</button></div>`
    : "";

  if (!el("chkGroup").checked) {
    container.innerHTML =
      state.results
        .map((item) => `<div class="entry-card">${renderVariantRow(item)}</div>`)
        .join("") + loadMoreHtml;
    return;
  }

  const groups = new Map();
  state.results.forEach((item) => {
    const keyText = String((item.matched_side === "en" ? item.en : item.vi) ?? "");
    const normKey = nfc(keyText).toLowerCase();
    if (!groups.has(normKey)) {
      groups.set(normKey, { label: keyText, items: [] });
    }
    groups.get(normKey).items.push(item);
  });

  container.innerHTML =
    Array.from(groups.values())
      .map(
        (g) => `
      <div class="group-card">
        <div class="group-header">
          <span class="group-source">${escapeHtml(g.label)}</span>
          ${g.items.length > 1 ? `<span class="group-count">${g.items.length} biến thể</span>` : ""}
        </div>
        ${g.items.map(renderVariantRow).join("")}
      </div>`
      )
      .join("") + loadMoreHtml;
}

function openEntryModal(mode, item = null) {
  el("fMode").value = mode;
  if (mode === "edit") {
    el("entryModalTitle").textContent = "Chỉnh sửa mục từ cá nhân";
  } else if (mode === "clone") {
    el("entryModalTitle").textContent = "Nhân bản mục mặc định thành mục cá nhân";
  } else {
    el("entryModalTitle").textContent = "Thêm mục từ cá nhân mới";
  }
  el("fId").disabled = mode === "edit";
  el("entryMsg").className = "msg-banner";

  if (item) {
    const isClone = mode === "clone";
    const targetPack = isClone || item.origin === "repo_default" ? "user_custom" : item.pack_id;
    if (Array.from(el("fPack").options).some((o) => o.value === targetPack)) {
      el("fPack").value = targetPack;
    }
    el("fId").value = isClone ? "" : item.id;
    el("fVi").value = item.vi;
    el("fEn").value = item.en;
    el("fDocTypes").value = (item.doc_types || []).join(", ");
    el("fTags").value = (item.tags || []).join(", ");
    el("fVariant").value = item.form_variant || "";
    el("fFormCode").value = item.form_code || "";
    el("fDocYear").value = item.doc_year || "";
    el("fDir").value = item.direction_origin || "vi->en";
    el("fStatus").value = item.status || "corpus";
    el("fSource").value = item.source || "";
    el("fNotes").value = item.notes || "";
  } else {
    el("entryForm").reset();
    const fp = el("filterPack").value;
    if (fp && Array.from(el("fPack").options).some((o) => o.value === fp)) {
      el("fPack").value = fp;
    }
    el("fStatus").value = "corpus";
  }
  el("entryModal").classList.add("open");
  document.body.classList.add("modal-open");
}

function renderStorageModalState() {
  const meta = state.meta;
  if (!meta) return;
  const storage = meta.storage || {};
  const osPaths = storage.os_paths || DEFAULT_OS_PATHS;

  el("stActiveMode").textContent = state.mode === "local" ? "Local Binary (Máy chủ nội bộ)" : "Vercel Web (Static + Trình duyệt)";
  el("stActivePath").textContent = storage.user_data_dir || (state.dirHandle ? `Thư mục: ${state.dirHandle.name}` : "localStorage (Trình duyệt)");

  el("pathWin").textContent = osPaths.windows || DEFAULT_OS_PATHS.windows;
  el("pathMac").textContent = osPaths.macos || DEFAULT_OS_PATHS.macos;
  el("pathLinux").textContent = osPaths.linux || DEFAULT_OS_PATHS.linux;

  const webFolderActions = el("stWebFolderActions");
  const reconnectBtn = el("btnReconnectFolder");
  const disconnectBtn = el("btnDisconnectFolder");
  if (state.mode === "local") {
    webFolderActions.classList.add("is-hidden");
  } else {
    webFolderActions.classList.remove("is-hidden");
    el("btnPickFolder").disabled = typeof window.showDirectoryPicker !== "function";
    el("btnPickFolder").title = typeof window.showDirectoryPicker === "function"
      ? "Chọn thư mục lưu overrides.json và packs/*.json"
      : "Trình duyệt này không hỗ trợ File System Access API (hãy dùng Chrome/Edge/Brave)";
    if (reconnectBtn) {
      const showReconnect = Boolean(!state.dirHandle && state.pendingDirHandle);
      reconnectBtn.classList.toggle("is-hidden", !showReconnect);
      if (showReconnect) {
        reconnectBtn.textContent = `Kết nối lại "${state.pendingDirHandle.name}"`;
      }
    }
    disconnectBtn.classList.toggle("is-hidden", !state.dirHandle);
  }

  const disabledDefaultsCount = (meta.disabled_defaults || []).length;
  const disabledPacksCount = (meta.disabled_default_packs || []).length;
  el("disabledCountsText").textContent = `${disabledDefaultsCount} mục từ tắt · ${disabledPacksCount} gói tắt`;

  const disabledPackSet = new Set(meta.disabled_default_packs || []);
  const defaultPacks = (meta.packs || []).filter((p) => (p.origin || "repo_default") === "repo_default");
  const mgr = el("defaultPacksManager");
  if (!defaultPacks.length) {
    mgr.innerHTML = `<div class="notes-line">Không có gói mặc định nào.</div>`;
    return;
  }

  mgr.innerHTML = defaultPacks
    .map((p) => {
      const isOff = disabledPackSet.has(p.id) || p.disabled;
      return `
        <div class="pack-mgr-item ${isOff ? "is-off" : ""}">
          <div>
            <strong>${escapeHtml(p.name)}</strong> <span class="badge">${p.count} mục</span>
            <div class="notes-line">${escapeHtml(p.description || p.id)}</div>
          </div>
          <button type="button" class="btn btn-sm ${isOff ? "btn-primary" : "btn-danger"} toggle-pack-btn" data-pack="${escapeHtml(p.id)}" data-disabled="${isOff ? "1" : "0"}">
            ${isOff ? "Bật gói" : "Tắt gói"}
          </button>
        </div>`;
    })
    .join("");
}

async function toggleDefault(payload) {
  if (state.mode === "local") {
    await api("/api/defaults/toggle", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } else {
    await staticToggleDefault(payload);
  }
  await loadMeta();
  await runSearch();
}

// --- Event Bindings ---

function syncModalBodyState() {
  const anyOpen = Boolean(document.querySelector(".modal-backdrop.open"));
  document.body.classList.toggle("modal-open", anyOpen);
}

function openModalEl(id) {
  el(id).classList.add("open");
  syncModalBodyState();
}

function closeModalEl(id) {
  el(id).classList.remove("open");
  syncModalBodyState();
}

// Apple-style interruptible 1D spring for the segmented control pill (§3, §4, §11)
const segSpring = { x: 0, w: 0, vx: 0, vw: 0, tx: 0, tw: 0, raf: 0, init: false };
function updateSegIndicator(immediate = false) {
  const group = el("dirSegGroup");
  const indicator = el("segIndicator");
  const active = group ? group.querySelector(".seg-btn.active") : null;
  if (!group || !indicator || !active) return;
  const gRect = group.getBoundingClientRect();
  const bRect = active.getBoundingClientRect();
  const targetX = bRect.left - gRect.left;
  const targetW = bRect.width;
  const reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  segSpring.tx = targetX;
  segSpring.tw = targetW;

  if (!segSpring.init || immediate || reduceMotion) {
    cancelAnimationFrame(segSpring.raf);
    segSpring.raf = 0;
    segSpring.x = targetX;
    segSpring.w = targetW;
    segSpring.vx = 0;
    segSpring.vw = 0;
    segSpring.init = true;
    indicator.style.transform = `translate3d(${targetX}px, 0, 0)`;
    indicator.style.width = `${targetW}px`;
    group.classList.add("spring-ready");
    return;
  }

  group.classList.add("spring-ready");
  if (segSpring.raf) return; // Already animating — seamlessly re-targets with current velocity
  let lastTs = performance.now();
  const stiffness = 380;
  const damping = 34; // Critically-damped crisp Apple settle
  const step = (ts) => {
    const dt = Math.min((ts - lastTs) / 1000, 0.032);
    lastTs = ts;
    const ax = (segSpring.tx - segSpring.x) * stiffness - segSpring.vx * damping;
    const aw = (segSpring.tw - segSpring.w) * stiffness - segSpring.vw * damping;
    segSpring.vx += ax * dt;
    segSpring.vw += aw * dt;
    segSpring.x += segSpring.vx * dt;
    segSpring.w += segSpring.vw * dt;

    indicator.style.transform = `translate3d(${segSpring.x}px, 0, 0)`;
    indicator.style.width = `${Math.max(0, segSpring.w)}px`;

    const settled =
      Math.abs(segSpring.tx - segSpring.x) < 0.2 &&
      Math.abs(segSpring.tw - segSpring.w) < 0.2 &&
      Math.abs(segSpring.vx) < 0.5 &&
      Math.abs(segSpring.vw) < 0.5;
    if (settled) {
      segSpring.x = segSpring.tx;
      segSpring.w = segSpring.tw;
      segSpring.vx = 0;
      segSpring.vw = 0;
      segSpring.raf = 0;
      indicator.style.transform = `translate3d(${segSpring.x}px, 0, 0)`;
      indicator.style.width = `${segSpring.w}px`;
    } else {
      segSpring.raf = requestAnimationFrame(step);
    }
  };
  segSpring.raf = requestAnimationFrame(step);
}

window.addEventListener("resize", () => updateSegIndicator(true));
window.addEventListener(
  "scroll",
  () => {
    const hdr = el("appHeader");
    if (hdr) hdr.classList.toggle("scrolled", window.scrollY > 6);
  },
  { passive: true }
);

document.querySelectorAll(".seg-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    updateSegIndicator(false);
    state.dir = btn.dataset.dir;
    runSearch();
  });
});

el("searchInput").addEventListener("input", () => {
  clearTimeout(state.debounceTimer);
  if (state.mode === "static") {
    runSearch();
  } else {
    state.debounceTimer = setTimeout(runSearch, 80);
  }
});
el("searchInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    clearTimeout(state.debounceTimer);
    runSearch();
  }
});
el("btnSearch").addEventListener("click", runSearch);
el("btnClear").addEventListener("click", () => {
  el("searchInput").value = "";
  el("searchInput").focus();
  runSearch();
});

["filterDocType", "filterPack", "filterStatus", "filterTag", "chkIncludeDisabled"].forEach((id) => {
  el(id).addEventListener("change", runSearch);
});
el("chkGroup").addEventListener("change", renderResults);

document.querySelectorAll(".chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    el("searchInput").value = chip.dataset.q;
    runSearch();
  });
});

el("resultsContainer").addEventListener("click", async (e) => {
  if (e.target.closest("#btnLoadMore")) {
    state.limit = Math.min(5000, state.limit + PAGE_SIZE);
    await runSearch(true);
    return;
  }
  if (e.target.closest("#btnResetFilters")) {
    el("searchInput").value = "";
    el("filterDocType").value = "";
    el("filterPack").value = "";
    el("filterStatus").value = "";
    el("filterTag").value = "";
    el("searchInput").focus();
    await runSearch();
    return;
  }
  const copyBtn = e.target.closest(".copy-btn");
  if (copyBtn) {
    const text = copyBtn.dataset.copy;
    try {
      await navigator.clipboard.writeText(text);
      if (!copyBtn.dataset.origLabel) copyBtn.dataset.origLabel = copyBtn.textContent;
      clearTimeout(copyBtn._copyTimer);
      copyBtn.textContent = "Đã chép!";
      copyBtn.classList.add("copied");
      copyBtn._copyTimer = setTimeout(() => {
        copyBtn.textContent = copyBtn.dataset.origLabel;
        copyBtn.classList.remove("copied");
      }, 1200);
    } catch {
      prompt("Sao chép cụm từ:", text);
    }
    return;
  }

  const toggleBtn = e.target.closest(".toggle-default-btn");
  if (toggleBtn) {
    if (toggleBtn.disabled) return;
    const id = toggleBtn.dataset.id;
    const currentlyDisabled = toggleBtn.dataset.disabled === "1";
    toggleBtn.disabled = true;
    try {
      await toggleDefault({ entry_id: id, disabled: !currentlyDisabled });
    } catch (err) {
      alert(err.message);
    } finally {
      toggleBtn.disabled = false;
    }
    return;
  }

  const cloneBtn = e.target.closest(".clone-btn");
  if (cloneBtn) {
    const item = state.results.find((r) => r.id === cloneBtn.dataset.id);
    if (item) openEntryModal("clone", item);
    return;
  }

  const editBtn = e.target.closest(".edit-btn");
  if (editBtn) {
    const item = state.results.find((r) => r.id === editBtn.dataset.id);
    if (item) openEntryModal("edit", item);
    return;
  }

  const delBtn = e.target.closest(".del-btn");
  if (delBtn) {
    if (delBtn.disabled) return;
    const id = delBtn.dataset.id;
    if (!confirm(`Xoá mục từ "${id}"?`)) return;
    delBtn.disabled = true;
    try {
      if (state.mode === "local") {
        await api(`/api/entries/${encodeURIComponent(id)}`, { method: "DELETE" });
      } else {
        await staticDeleteEntry(id);
      }
      await loadMeta();
      await runSearch();
    } catch (err) {
      alert(err.message);
    } finally {
      delBtn.disabled = false;
    }
  }
});

el("btnAddEntry").addEventListener("click", () => openEntryModal("create"));
el("btnCancelEntry").addEventListener("click", () => closeModalEl("entryModal"));

el("entryForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const submitBtn = e.target.querySelector('button[type="submit"]');
  if (submitBtn && submitBtn.disabled) return;
  const mode = el("fMode").value;
  const payload = {
    pack_id: el("fPack").value,
    id: el("fId").value.trim(),
    vi: el("fVi").value.trim(),
    en: el("fEn").value.trim(),
    doc_types: el("fDocTypes").value.split(",").map((s) => s.trim()).filter(Boolean),
    tags: el("fTags").value.split(",").map((s) => s.trim()).filter(Boolean),
    form_variant: el("fVariant").value.trim(),
    form_code: el("fFormCode").value.trim(),
    doc_year: el("fDocYear").value.trim(),
    direction_origin: el("fDir").value,
    status: el("fStatus").value,
    source: el("fSource").value.trim(),
    notes: el("fNotes").value.trim(),
  };
  if (submitBtn) submitBtn.disabled = true;
  try {
    if (state.mode === "local") {
      if (mode === "edit") {
        await api(`/api/entries/${encodeURIComponent(payload.id)}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
      } else {
        await api("/api/entries", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
      }
    } else {
      if (mode === "edit") {
        await staticUpdateEntry(payload.id, payload);
      } else {
        await staticCreateEntry(payload);
      }
    }
    closeModalEl("entryModal");
    await loadMeta();
    await runSearch();
  } catch (err) {
    el("entryMsg").textContent = err.message;
    el("entryMsg").className = "msg-banner err";
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
});

// Import / Export Modal
el("btnOpenIO").addEventListener("click", () => {
  el("ioMsg").className = "msg-banner";
  openModalEl("ioModal");
});
el("btnCloseIO").addEventListener("click", () => closeModalEl("ioModal"));
el("btnExportJson").addEventListener("click", () => {
  const pack = el("ioPack").value || "all";
  if (state.mode === "local") {
    window.location.href = `/api/export?format=json&pack=${encodeURIComponent(pack)}`;
  } else {
    staticExport("json", pack);
  }
});
el("btnExportCsv").addEventListener("click", () => {
  const pack = el("ioPack").value || "all";
  if (state.mode === "local") {
    window.location.href = `/api/export?format=csv&pack=${encodeURIComponent(pack)}`;
  } else {
    staticExport("csv", pack);
  }
});
el("btnDoImport").addEventListener("click", async () => {
  const btn = el("btnDoImport");
  if (btn.disabled) return;
  const file = el("ioFile").files[0];
  if (!file) {
    el("ioMsg").textContent = "Vui lòng chọn tệp JSON hoặc CSV.";
    el("ioMsg").className = "msg-banner err";
    return;
  }
  if (file.size > MAX_IMPORT_BYTES) {
    el("ioMsg").textContent = "Tệp vượt quá giới hạn 10 MB.";
    el("ioMsg").className = "msg-banner err";
    return;
  }
  btn.disabled = true;
  try {
    const content = await file.text();
    const packVal = el("ioPack").value;
    const reqBody = {
      format: el("ioFormat").value,
      mode: el("ioMode").value,
      pack_id: packVal === "all" || packVal === "user" ? "" : packVal,
      content,
    };
    const res = state.mode === "local"
      ? await api("/api/import", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(reqBody),
        })
      : await staticImport(reqBody);
    const skippedPart = res.skipped ? `, ${res.skipped} bỏ qua` : "";
    el("ioMsg").textContent = `Import thành công: +${res.added} mới, ${res.updated} cập nhật${skippedPart} (tổng ${res.total_entries} mục từ).`;
    el("ioMsg").className = "msg-banner ok";
    await loadMeta();
    await runSearch();
  } catch (err) {
    el("ioMsg").textContent = err.message;
    el("ioMsg").className = "msg-banner err";
  } finally {
    btn.disabled = false;
  }
});

// Storage, Migration & Defaults Modal
el("btnStorageMgr").addEventListener("click", () => {
  el("storageMsg").className = "msg-banner";
  renderStorageModalState();
  openModalEl("storageModal");
});
el("btnCloseStorage").addEventListener("click", () => closeModalEl("storageModal"));

// Backdrop click & Escape dismissal for all modals (Spatial consistency §7)
document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
  backdrop.addEventListener("click", (e) => {
    if (e.target === backdrop) {
      backdrop.classList.remove("open");
      syncModalBodyState();
    }
  });
});

el("btnReconnectFolder").addEventListener("click", async () => {
  const handle = state.pendingDirHandle;
  if (!handle) return;
  const btn = el("btnReconnectFolder");
  if (btn.disabled) return;
  btn.disabled = true;
  try {
    await ensureDirWritePermission(handle);
    await loadUserDataFromFolder(handle);
    state.dirHandle = handle;
    state.pendingDirHandle = null;
    await loadMeta();
    await runSearch();
    el("storageMsg").textContent = `Đã kết nối lại thư mục "${handle.name}".`;
    el("storageMsg").className = "msg-banner ok";
  } catch (err) {
    el("storageMsg").textContent = err.message || "Không thể cấp lại quyền cho thư mục.";
    el("storageMsg").className = "msg-banner err";
  } finally {
    btn.disabled = false;
  }
});

el("btnPickFolder").addEventListener("click", async () => {
  if (typeof window.showDirectoryPicker !== "function") {
    el("storageMsg").textContent = "Trình duyệt không hỗ trợ chọn thư mục trực tiếp. Hãy dùng Chrome/Edge/Brave hoặc dùng Export Backup JSON.";
    el("storageMsg").className = "msg-banner err";
    return;
  }
  const btn = el("btnPickFolder");
  if (btn.disabled) return;
  btn.disabled = true;
  try {
    const handle = await window.showDirectoryPicker({ mode: "readwrite" });
    await loadUserDataFromFolder(handle);
    state.dirHandle = handle;
    state.pendingDirHandle = null;
    await idbSetDirHandle(handle);
    await loadMeta();
    await runSearch();
    el("storageMsg").textContent = `Đã kết nối thư mục "${handle.name}". Mọi thay đổi sẽ lưu trực tiếp vào overrides.json và packs/*.json.`;
    el("storageMsg").className = "msg-banner ok";
  } catch (err) {
    if (err && err.name === "AbortError") return;
    el("storageMsg").textContent = err.message || "Không thể mở thư mục.";
    el("storageMsg").className = "msg-banner err";
  } finally {
    btn.disabled = false;
  }
});

el("btnDisconnectFolder").addEventListener("click", async () => {
  state.dirHandle = null;
  state.pendingDirHandle = null;
  await idbClearDirHandle();
  await loadMeta();
  el("storageMsg").textContent = "Đã ngắt kết nối thư mục. Đang sử dụng bộ nhớ trình duyệt (localStorage).";
  el("storageMsg").className = "msg-banner ok";
});

el("btnExportUserBackup").addEventListener("click", () => {
  if (state.mode === "local") {
    window.location.href = "/api/export?format=json&pack=user";
  } else {
    staticExport("json", "user");
  }
});

el("inpImportUserBackup").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  try {
    if (file.size > MAX_IMPORT_BYTES) {
      throw new Error("Tệp backup vượt quá giới hạn 10 MB.");
    }
    const content = await file.text();
    const reqBody = { format: "json", mode: "merge", pack_id: "", content };
    const res = state.mode === "local"
      ? await api("/api/import", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(reqBody),
        })
      : await staticImport(reqBody);
    el("storageMsg").textContent = `Khôi phục dữ liệu cá nhân thành công: +${res.added} mới, ${res.updated} cập nhật.`;
    el("storageMsg").className = "msg-banner ok";
    await loadMeta();
    await runSearch();
  } catch (err) {
    el("storageMsg").textContent = err.message;
    el("storageMsg").className = "msg-banner err";
  } finally {
    e.target.value = "";
  }
});

document.querySelectorAll(".copy-path-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const targetEl = el(btn.dataset.pathTarget);
    const text = targetEl ? targetEl.textContent : "";
    try {
      await navigator.clipboard.writeText(text);
      if (!btn.dataset.origLabel) btn.dataset.origLabel = btn.textContent;
      clearTimeout(btn._copyTimer);
      btn.textContent = "Đã chép!";
      btn.classList.add("copied");
      btn._copyTimer = setTimeout(() => {
        btn.textContent = btn.dataset.origLabel;
        btn.classList.remove("copied");
      }, 1200);
    } catch {
      prompt("Sao chép đường dẫn:", text);
    }
  });
});

el("defaultPacksManager").addEventListener("click", async (e) => {
  const btn = e.target.closest(".toggle-pack-btn");
  if (!btn || btn.disabled) return;
  const packId = btn.dataset.pack;
  const currentlyDisabled = btn.dataset.disabled === "1";
  btn.disabled = true;
  try {
    await toggleDefault({ pack_id: packId, disabled: !currentlyDisabled });
  } catch (err) {
    el("storageMsg").textContent = err.message;
    el("storageMsg").className = "msg-banner err";
  } finally {
    btn.disabled = false;
  }
});

el("btnResetDefaults").addEventListener("click", async () => {
  const btn = el("btnResetDefaults");
  if (btn.disabled) return;
  btn.disabled = true;
  try {
    await toggleDefault({ reset_all: true });
    el("storageMsg").textContent = "Đã bật lại toàn bộ mục từ và gói mặc định.";
    el("storageMsg").className = "msg-banner ok";
  } catch (err) {
    el("storageMsg").textContent = err.message;
    el("storageMsg").className = "msg-banner err";
  } finally {
    btn.disabled = false;
  }
});

let slashShortcutTs = 0;
el("searchInput").addEventListener("beforeinput", (e) => {
  if (e.data === "/" && performance.now() - slashShortcutTs < 120) {
    e.preventDefault();
  }
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    const openModal = document.querySelector(".modal-backdrop.open");
    if (openModal) {
      openModal.classList.remove("open");
      syncModalBodyState();
    }
    return;
  }
  if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
  const active = document.activeElement;
  if (
    !active ||
    ["INPUT", "TEXTAREA", "SELECT"].includes(active.tagName) ||
    active.isContentEditable ||
    document.querySelector(".modal-backdrop.open")
  ) {
    return;
  }
  e.preventDefault();
  slashShortcutTs = performance.now();
  el("searchInput").focus();
});

// Init
(async () => {
  try {
    requestAnimationFrame(() => updateSegIndicator(true));
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(() => updateSegIndicator(true));
    }
    await detectMode();
    if (state.mode === "static") {
      await initStaticRepoDb();
    }
    await loadMeta();
    await runSearch();
  } catch (err) {
    el("resultSummary").textContent = `Lỗi khởi tạo: ${err.message}`;
  }
})();
