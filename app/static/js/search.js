/* Search (home) view. */
import { api } from './api.js';
import { CONFIG, loadConfig, state } from './state.js';
import { asOf, searchOffline } from './offline.js';
import { bookItem, errorHTML } from './ui.js';
import { $, debounce, esc, view, ICON_CAMERA } from './util.js';

// ---------- Search (home) ----------

export function renderSearch() {
  view.innerHTML = `
    <div class="searchbox">
      <div class="field">
        <svg class="icon" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
        <input id="q" type="search" placeholder="Do we own…? Title, author, ISBN" autocomplete="off"
               autocapitalize="off" spellcheck="false" enterkeyhint="search" value="${esc(state.q)}">
        <button class="clear ${state.q ? '' : 'hidden'}" id="clear" aria-label="Clear">×</button>
      </div>
    </div>
    <a class="btn block" href="#/scan">${ICON_CAMERA} Scan a barcode</a>
    <div id="results" style="margin-top:14px"></div>`;

  const input = $('#q');
  const results = $('#results');
  const clear = $('#clear');

  let runId = 0;   // a slower, older response must never overwrite newer results
  const run = async () => {
    const id = ++runId;
    const q = input.value.trim();
    state.q = input.value;
    clear.classList.toggle('hidden', !q);
    if (!q) return showHome(results, () => id === runId);
    try {
      const res = await api(`/api/search?q=${encodeURIComponent(q)}`);
      if (id !== runId) return; // a newer search is in flight
      results.innerHTML = searchResultsHTML(q, res);
    } catch (e) {
      if (id !== runId) return;
      // No signal: answer from the copy of the library kept on this device, if there is one.
      const local = e.network ? await searchOffline(q) : null;
      if (id !== runId) return;
      results.innerHTML = local ? searchResultsHTML(q, local) : errorHTML(e, false);
    }
  };
  input.addEventListener('input', debounce(run, 120));
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') input.blur(); });
  clear.onclick = () => { input.value = ''; run(); input.focus(); };
  run();
  if (!state.q && matchMedia('(pointer: fine)').matches) input.focus();
}

/** Green only for an ISBN or main-title match; everything else is a suggestion. */
function searchResultsHTML(q, res) {
  const { owned, similar, mentioned, total } = res;
  const banner = res.offline
    ? `<p class="offlinebar" role="status">Offline, library as of ${esc(asOf(res.at))}. Details need a connection.</p>` : '';
  const list = (books) => `<div class="list">${books.map(bookItem).join('')}</div>`;
  const shown = owned.length + similar.length + mentioned.length;
  const capped = total > shown ? `<p class="small muted">Showing ${shown} of ${total} matches</p>` : '';
  const addBtn = `<a class="btn block" href="#/add?q=${encodeURIComponent(q)}">Look it up &amp; add it</a>`;
  let html = '';
  if (owned.length) {
    const who = owned.map((b) => (b.owner ? `${b.owner}'s copy` : 'In your library'));
    html += `<div class="verdict own"><span class="mark">✓</span><div>You own ${owned.length === 1 ? 'this' : `${owned.length} matching books`}
        <div class="sub">${esc(who.join(', '))}</div></div></div>${list(owned)}`;
    if (similar.length) html += `<h2>Related books</h2>${list(similar)}`;
  } else if (similar.length) {
    html += `<div class="verdict maybe"><span class="mark">?</span><div>Did you mean…?
        <div class="sub">Nothing in your library has exactly this title</div></div></div>${list(similar)}${addBtn}`;
  } else {
    html += `<div class="verdict none"><span class="mark">✗</span><div>Not in your library
        <div class="sub">No title, author or ISBN matches “${esc(q)}”</div></div></div>${addBtn}`;
  }
  if (mentioned.length) html += `<h2>Also mentioned in</h2><p class="small muted">Notes, publisher or edition text</p>${list(mentioned)}`;
  return `${banner}<div${res.offline ? ' class="offline"' : ''}>${html}${capped}</div>`;
}

async function showHome(results, current = () => true) {
  await loadConfig();
  if (!current()) return;
  if (!CONFIG.count) {
    results.innerHTML = `<div class="empty"><div class="big">📚</div>
      <p>Your library is empty.</p>
      <p><a class="btn primary" href="#/scan">Scan a barcode</a></p>
      <p class="small">or <a href="#/add">add a book by hand</a></p></div>`;
    return;
  }
  let recent;
  try { recent = await api('/api/books?sort=recent&limit=5'); } catch (e) {
    if (current()) results.innerHTML = errorHTML(e, false);
    return;
  }
  if (!current()) return;
  const nudge = CONFIG.missing_isbn
    ? `<a class="verdict maybe" href="#/library?missing=1" style="text-decoration:none"><span class="mark">▮▯▮</span>
         <div>${CONFIG.missing_isbn} book${CONFIG.missing_isbn === 1 ? '' : 's'} still need a barcode scan
         <div class="sub">Tap to see them, then scan to fill in ISBN and edition</div></div></a>` : '';
  results.innerHTML = `${nudge}<p class="stats">${CONFIG.count} book${CONFIG.count === 1 ? '' : 's'} in your library</p>
    <h2>Recently added</h2><div class="list">${recent.map(bookItem).join('')}</div>`;
}
