/* Search (home) view. */
import { api } from './api.js';
import { CONFIG, loadConfig, state } from './state.js';
import { bookItem } from './ui.js';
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

  const run = async () => {
    const q = input.value.trim();
    state.q = input.value;
    clear.classList.toggle('hidden', !q);
    if (!q) return showHome(results);
    try {
      const books = await api(`/api/search?q=${encodeURIComponent(q)}`);
      if (input.value.trim() !== q) return; // a newer search is in flight
      results.innerHTML = books.length
        ? `<div class="verdict own"><span class="mark">✓</span><div>You own ${books.length === 1 ? 'this' : `${books.length} matches`}
             <div class="sub">${books.length === 1 ? esc(books[0].owner ? `${books[0].owner}'s copy` : 'In your library') : 'Tap one for details'}</div></div></div>
           <div class="list">${books.map(bookItem).join('')}</div>`
        : `<div class="verdict none"><span class="mark">✗</span><div>Not in your library
             <div class="sub">No title, author or ISBN matches “${esc(q)}”</div></div></div>
           <a class="btn block" href="#/add?q=${encodeURIComponent(q)}">Look it up &amp; add it</a>`;
    } catch (e) {
      results.innerHTML = `<p class="muted">${esc(e.message)}</p>`;
    }
  };
  input.addEventListener('input', debounce(run, 120));
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') input.blur(); });
  clear.onclick = () => { input.value = ''; run(); input.focus(); };
  run();
  if (!state.q && matchMedia('(pointer: fine)').matches) input.focus();
}

async function showHome(results) {
  await loadConfig();
  if (!CONFIG.count) {
    results.innerHTML = `<div class="empty"><div class="big">📚</div>
      <p>Your library is empty.</p>
      <p><a class="btn primary" href="#/scan">Scan a barcode</a></p>
      <p class="small">or <a href="#/add">add a book by hand</a></p></div>`;
    return;
  }
  const recent = await api('/api/books?sort=recent&limit=5');
  const nudge = CONFIG.missing_isbn
    ? `<a class="verdict maybe" href="#/library?missing=1" style="text-decoration:none"><span class="mark">▮▯▮</span>
         <div>${CONFIG.missing_isbn} book${CONFIG.missing_isbn === 1 ? '' : 's'} still need a barcode scan
         <div class="sub">Tap to see them, then scan to fill in ISBN and edition</div></div></a>` : '';
  results.innerHTML = `${nudge}<p class="stats">${CONFIG.count} book${CONFIG.count === 1 ? '' : 's'} in your library</p>
    <h2>Recently added</h2><div class="list">${recent.map(bookItem).join('')}</div>`;
}
