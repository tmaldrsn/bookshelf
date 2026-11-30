/* Search with no signal (B12): a compact copy of the library lives in IndexedDB and is searched here in the
   browser with the same verdict rules as app/db.py search(). No shelf location is stored (owner rule 6). */
import { api } from './api.js';

const DB_NAME = 'bookshelf';
const STORE = 'kv';
const KEY = 'library';
const REFRESH_AFTER = 5 * 60 * 1000;

// ---------- storage ----------

function open() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function idb(mode, fn) {
  const db = await open();
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, mode);
      const req = fn(tx.objectStore(STORE));
      tx.oncomplete = () => resolve(req.result);
      tx.onerror = () => reject(tx.error);
    });
  } finally { db.close(); }
}

/** The saved copy: { books, at } or null. */
export async function loadSnapshot() {
  try { return (await idb('readonly', (s) => s.get(KEY))) || null; } catch { return null; }
}

/** Download a fresh copy in the background; failures are silent because this is only a fallback. */
export async function refreshSnapshot(force = false) {
  try {
    if (!force) {
      const have = await loadSnapshot();
      if (have && Date.now() - have.at < REFRESH_AFTER) return;
    }
    const books = await api('/api/snapshot');
    await idb('readwrite', (s) => s.put({ books, at: Date.now() }, KEY));
  } catch { /* offline, or no IndexedDB (private mode): searching offline just won't be available */ }
}

export function startSnapshotRefresh() {
  refreshSnapshot();
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshSnapshot(); });
}

// ---------- matching (mirrors app/db.py) ----------

const ARTICLES = new Set(['the', 'a', 'an']);
const FUZZY_CUTOFF = 0.72;

const fold = (t) => String(t || '').normalize('NFKD').replace(/\p{M}/gu, '');
export const tokens = (t) => fold(t).toLowerCase().match(/[\p{L}\p{N}_]+/gu) || [];
const dropArticle = (ts) => (ts.length > 1 && ARTICLES.has(ts[0]) ? ts.slice(1) : ts);
const words = (t) => String(t || '').toLowerCase().match(/[\p{L}\p{N}_]+/gu) || [];

function mainTitle(title) {
  const main = String(title || '').split(/\s*[:(\[–—]|\s+-\s+/, 1)[0];
  return words(main).length ? main : (title || '');
}

function withinOne(a, b) {
  if (a === b) return true;
  if (Math.abs(a.length - b.length) > 1) return false;
  if (a.length === b.length) {
    const diff = [];
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) diff.push(i);
    return diff.length === 1 || (diff.length === 2 && diff[1] === diff[0] + 1
      && a[diff[0]] === b[diff[1]] && a[diff[1]] === b[diff[0]]);
  }
  const [short, long] = a.length < b.length ? [a, b] : [b, a];
  let i = 0;
  while (i < short.length && short[i] === long[i]) i++;
  return short.slice(i) === long.slice(i + 1);
}

function sameTitle(wanted, have) {
  if (!wanted.length || wanted.length !== have.length) return false;
  let typos = 0;
  for (let i = 0; i < wanted.length; i++) {
    const w = wanted[i], h = have[i];
    if (w === h) continue;
    if (w.length >= 5 && h.length >= 5 && withinOne(w, h)) { typos++; continue; }
    return false;
  }
  return typos <= 1;
}

function ownsTitle(query, b) {
  const authorWords = new Set(tokens(b.authors));
  const qTokens = tokens(query);
  const variants = [dropArticle(tokens(mainTitle(query))), dropArticle(qTokens)];
  if (authorWords.size) {
    const rest = qTokens.filter((t) => !authorWords.has(t));
    if (rest.length && rest.length < qTokens.length) variants.push(dropArticle(rest));
  }
  const haves = [dropArticle(tokens(mainTitle(b.title))), dropArticle(tokens(b.title)),
    dropArticle(tokens(`${b.title} ${b.subtitle}`))];
  return variants.some((v) => haves.some((h) => sameTitle(v, h)));
}

const cleanIsbn = (v) => String(v || '').replace(/[^0-9Xx]/g, '').toUpperCase();

function isbn10to13(i10) {
  const core = `978${i10.slice(0, 9)}`;
  const total = [...core].reduce((s, d, i) => s + (i % 2 === 0 ? 1 : 3) * Number(d), 0);
  return core + String((10 - (total % 10)) % 10);
}

function isbn13to10(i13) {
  if (!i13.startsWith('978')) return '';
  const core = i13.slice(3, 12);
  const total = [...core].reduce((s, d, i) => s + (10 - i) * Number(d), 0);
  const check = (11 - (total % 11)) % 11;
  return core + (check === 10 ? 'X' : String(check));
}

function isbnPair(clean) {
  return clean.length === 13 ? [clean, isbn13to10(clean)] : [isbn10to13(clean), clean];
}

/** Number of characters in matching blocks (difflib's idea of similarity), for "Did you mean…?" suggestions. */
function matchingChars(x, y) {
  if (!x.length || !y.length) return 0;
  let best = 0, bi = 0, bj = 0;
  let prev = new Array(y.length + 1).fill(0);
  for (let i = 1; i <= x.length; i++) {
    const cur = new Array(y.length + 1).fill(0);
    for (let j = 1; j <= y.length; j++) {
      if (x[i - 1] === y[j - 1]) {
        cur[j] = prev[j - 1] + 1;
        if (cur[j] > best) { best = cur[j]; bi = i; bj = j; }
      }
    }
    prev = cur;
  }
  if (!best) return 0;
  return best + matchingChars(x.slice(0, bi - best), y.slice(0, bj - best)) + matchingChars(x.slice(bi), y.slice(bj));
}

const ratio = (a, b) => (a.length + b.length ? (2 * matchingChars(a, b)) / (a.length + b.length) : 1);

function fuzzyScore(q, b) {
  const n = Math.max(1, q.split(/\s+/).length);
  let best = 0;
  for (const text of [b.title, `${b.title} ${b.subtitle}`, b.authors]) {
    const t = String(text || '').toLowerCase();
    if (!t) continue;
    best = Math.max(best, ratio(q, t));
    const ws = t.split(/\s+/);
    for (let i = 0; i < Math.max(1, ws.length - n + 1); i++) best = Math.max(best, ratio(q, ws.slice(i, i + n).join(' ')));
  }
  return best;
}

/** Same shape as /api/search, plus `offline: true` and `at`. `mentioned` is empty: notes are not stored here. */
export function searchSnapshot(snapshot, q, limit = 25) {
  const out = { verdict: 'none', owned: [], similar: [], mentioned: [], total: 0, offline: true, at: snapshot.at };
  q = (q || '').trim();
  if (!q) return out;
  const books = snapshot.books.map((b) => ({ tags: [], cover: '', ...b }));
  const isbnQuery = [10, 13].includes(cleanIsbn(q).length) && /^[0-9Xx\-\s]+$/.test(q);
  let owned = [];
  if (isbnQuery) {
    const [i13, i10] = isbnPair(cleanIsbn(q));
    owned = books.filter((b) => (b.isbn13 && b.isbn13 === i13) || (b.isbn10 && b.isbn10 === i10));
  }
  if (!owned.length) owned = books.filter((b) => ownsTitle(q, b));
  const ownedIds = new Set(owned.map((b) => b.id));

  const qt = tokens(q);
  let similar = [];
  if (qt.length) {
    similar = books.filter((b) => {
      if (ownedIds.has(b.id)) return false;
      const bt = tokens(`${b.title} ${b.subtitle} ${b.authors} ${b.isbn13} ${b.isbn10}`);
      return qt.every((t) => bt.some((x) => x.startsWith(t)));
    });
  }
  if (!similar.length && !isbnQuery) {
    const lq = q.toLowerCase();
    similar = books.filter((b) => !ownedIds.has(b.id) && fuzzyScore(lq, b) >= FUZZY_CUTOFF);
  }
  out.owned = owned.slice(0, limit);
  out.similar = similar.slice(0, limit);
  out.total = owned.length + similar.length;
  out.verdict = out.owned.length ? 'owned' : out.similar.length ? 'similar' : 'none';
  return out;
}

export async function searchOffline(q) {
  const snap = await loadSnapshot();
  return snap ? searchSnapshot(snap, q) : null;
}

export function asOf(at) {
  return new Date(at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}
