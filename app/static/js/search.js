/* Search (home) view. */
import { api } from './api.js';
import { CONFIG, loadConfig, state } from './state.js';
import { asOf, searchOffline } from './offline.js';
import { wishBanner, wireWishButtons } from './wishlist.js';
import { bookItem, coverHTML, errorHTML } from './ui.js';
import { $, debounce, esc, store, view, ICON_BARCODE } from './util.js';

// ---------- Search (home) ----------

export function renderSearch(_m, params) {
  if (params && params.get('q')) state.q = params.get('q');
  view.innerHTML = `
    <div class="searchbox" role="search">
      <div class="field">
        <svg class="icon" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
        <input id="q" type="search" placeholder="Title, author or ISBN" aria-label="Search your library" autocomplete="off"
               autocapitalize="off" spellcheck="false" enterkeyhint="search" value="${esc(state.q)}">
        <button class="clear ${state.q ? '' : 'hidden'}" id="clear" aria-label="Clear search">×</button>
        <a class="scanin" href="#/scan" aria-label="Scan a barcode">${ICON_BARCODE}</a>
      </div>
    </div>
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
      wireWishButtons(results, () => run());
    } catch (e) {
      if (id !== runId) return;
      // No signal: answer from the copy of the library kept on this device, if there is one.
      const local = e.network ? await searchOffline(q) : null;
      if (id !== runId) return;
      results.innerHTML = local ? searchResultsHTML(q, local) : errorHTML(e, false);
    }
  };
  input.addEventListener('input', debounce(run, 120));
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { rememberSearch(input.value); input.blur(); } });
  results.addEventListener('click', (e) => { if (e.target.closest('a.item')) rememberSearch(input.value); });
  results.addEventListener('click', (e) => {
    const chip = e.target.closest('[data-recent]');
    if (chip) { input.value = chip.dataset.recent; run(); }
    if (e.target.closest('#clearRecent')) { store('recent', '[]'); run(); }
  });
  clear.onclick = () => { input.value = ''; run(); input.focus(); };
  run();
  if (!state.q && matchMedia('(pointer: fine)').matches) input.focus();
}

const RECENT_MAX = 6;

function agoText(days) {
  if (days == null) return 'never';
  if (days < 1) return 'today';
  const d = Math.floor(days);
  return d === 1 ? 'yesterday' : `${d} days ago`;
}

function recentSearches() {
  try { return JSON.parse(store('recent') || '[]').filter((x) => typeof x === 'string'); } catch { return []; }
}

function rememberSearch(q) {
  q = (q || '').trim();
  if (q.length < 2) return;
  store('recent', JSON.stringify([q, ...recentSearches().filter((x) => x.toLowerCase() !== q.toLowerCase())].slice(0, RECENT_MAX)));
}

/** Green only for an ISBN or main-title match; everything else is a suggestion. */
function searchResultsHTML(q, res) {
  const { owned, similar, mentioned, total } = res;
  const banner = res.offline
    ? `<p class="offlinebar" role="status">Offline, library as of ${esc(asOf(res.at))}. Details need a connection.</p>` : '';
  const list = (books) => `<div class="list">${books.map(bookItem).join('')}</div>`;
  const shown = owned.length + similar.length + mentioned.length;
  const capped = total > shown ? `<p class="small muted">Showing ${shown} of ${total} matches</p>` : '';
  const addBtn = `<a class="btn block" href="#/add?q=${encodeURIComponent(q)}">Look it up &amp; add it</a>
    <button class="btn block" style="margin-top:10px" data-wish-add="${esc(q)}">Add to wishlist</button>`;
  const wishes = res.wishes || [];
  let html = wishBanner(wishes, { owned: owned.length > 0 });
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
    results.innerHTML = `<div class="empty"><svg class="bigicon" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h4v16H4zM10 4h4v16h-4zM16.5 5.2l3.8-1 3.2 15.5-3.8 1z" transform="translate(-1 0)"/></svg>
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
  let lent = [];
  if (CONFIG.lent) { try { lent = (await api('/api/loans')).lent; } catch { /* the rest of home still works */ } }
  if (!current()) return;
  const lentHTML = lent.length
    ? `<h2>Lent out</h2><div class="list">${lent.map((l) => `<a class="item" href="#/book/${l.book_id}">${coverHTML({ cover: l.cover, title: l.title })}
        <div class="meta"><div class="title">${esc(l.title)}</div><div class="authors">With ${esc(l.borrower)}</div>
        <div class="chips"><span class="chip ${l.overdue ? 'warn' : ''}">${l.days_out} day${l.days_out === 1 ? '' : 's'}${l.overdue ? ' · overdue' : ''}</span></div></div></a>`).join('')}</div>` : '';
  let releases = [];
  if (CONFIG.releases) { try { releases = await api('/api/releases'); } catch { /* optional */ } }
  if (!current()) return;
  const releasesHTML = releases.length
    ? `<h2>New from authors you own</h2><div class="list">${releases.slice(0, 5).map((r) => `<div class="card" style="margin-bottom:10px" data-release="${r.id}">
        <div class="item" style="padding:0">${coverHTML({ cover: r.cover_url, title: r.title })}
          <div class="meta"><div class="title">${esc(r.title)}</div><div class="authors">${esc(r.author)}${r.year ? ` · ${esc(r.year)}` : ''}</div></div></div>
        <div class="actions"><button class="btn primary" data-rel-wish="${r.id}">Add to wishlist</button>
          <button class="btn" data-rel-dismiss="${r.id}">Dismiss</button></div></div>`).join('')}</div>` : '';
  const bk = CONFIG.backup;
  const bkText = !bk ? '' : bk.state === 'ok' ? `Last backup ${agoText(bk.age_days)}`
    : bk.state === 'never' ? 'No backup yet' : bk.state === 'failed' ? `The last backup failed: ${bk.message}`
      : `Last backup ${agoText(bk.age_days)}`;
  const backupHTML = bk && bk.state !== 'ok'
    ? `<div class="verdict maybe" role="alert"><span class="mark">!</span><div>${esc(bkText)}
        <div class="sub">Your library is only as safe as its newest backup. See Backups in the README.</div></div></div>` : '';
  const backupLine = bk && bk.state === 'ok' ? `<p class="small muted">${esc(bkText)}</p>` : '';
  const recents = recentSearches();
  const recentHTML = recents.length
    ? `<h2>Recent searches</h2><div class="recents">${recents.map((r) => `<button class="chipbtn" data-recent="${esc(r)}">${esc(r)}</button>`).join('')}
         <button class="linkbtn" id="clearRecent">Clear</button></div>` : '';
  const goalHTML = CONFIG.goal
    ? `<a class="card goalcard" href="#/stats"><div><strong>${CONFIG.read_this_year} of ${CONFIG.goal}</strong> books read in ${CONFIG.year}</div>
         <div class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="${CONFIG.goal}" aria-valuenow="${Math.min(CONFIG.read_this_year, CONFIG.goal)}"
              aria-label="Reading goal"><span style="width:${Math.min(100, Math.round((100 * CONFIG.read_this_year) / CONFIG.goal))}%"></span></div></a>` : '';
  results.innerHTML = `${backupHTML}${nudge}${goalHTML}${lentHTML}${releasesHTML}${recentHTML}<p class="stats">${CONFIG.count} book${CONFIG.count === 1 ? '' : 's'} in your library</p>${backupLine}
    <h2>Recently added</h2><div class="list">${recent.map(bookItem).join('')}</div>`;
}

/** Suggestion buttons on the home screen: add to the wishlist, or dismiss for good. */
document.addEventListener('click', async (e) => {
  const wish = e.target.closest('[data-rel-wish]');
  const dismiss = e.target.closest('[data-rel-dismiss]');
  const btn = wish || dismiss;
  if (!btn) return;
  btn.disabled = true;
  try {
    await api(`/api/releases/${(wish ? btn.dataset.relWish : btn.dataset.relDismiss)}/${wish ? 'wish' : 'dismiss'}`, { method: 'POST' });
    btn.closest('[data-release]')?.remove();
    CONFIG.releases = Math.max(0, CONFIG.releases - 1);
    if (wish) CONFIG.wishes += 1;
  } catch (err) { btn.disabled = false; }
});
