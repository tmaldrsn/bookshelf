/* Library view. */
import { apiList } from './api.js';
import { CONFIG, loadConfig, state } from './state.js';
import { coverHTML, errorHTML } from './ui.js';
import { $, $$, esc, view } from './util.js';

// ---------- Library ----------

export async function renderLibrary(_m, params) {
  await loadConfig();
  const s = state.lib;
  if (params && params.get('missing')) s.missing = true;
  const ownerList = CONFIG.owners;
  view.innerHTML = `
    <div class="topbar"><h1>Library</h1><span class="stats" id="libcount"></span></div>
    <div class="filters" id="ownerFilters">
      <button data-owner="" class="${s.owner ? '' : 'on'}">Everyone</button>
      ${ownerList.map((o) => `<button data-owner="${esc(o)}" class="${s.owner === o ? 'on' : ''}">${esc(o)}</button>`).join('')}
      ${CONFIG.missing_isbn || s.missing ? `<button data-missing="1" class="${s.missing ? 'on' : ''}">Needs ISBN (${CONFIG.missing_isbn})</button>` : ''}
      <button data-read="read" class="${s.read === 'read' ? 'on' : ''}">Read</button>
      <button data-read="unread" class="${s.read === 'unread' ? 'on' : ''}">Unread</button>
    </div>
    <div class="row" style="margin-bottom:14px">
      <select id="tag" aria-label="Tag"><option value="">All tags</option>
        ${CONFIG.tags.map((t) => `<option ${t === s.tag ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select>
      <select id="sort" aria-label="Sort">
        <option value="recent" ${s.sort === 'recent' ? 'selected' : ''}>Recently added</option>
        <option value="title" ${s.sort === 'title' ? 'selected' : ''}>Title A–Z</option>
        <option value="author" ${s.sort === 'author' ? 'selected' : ''}>Author A–Z</option>
        <option value="series" ${s.sort === 'series' ? 'selected' : ''}>Series</option>
        <option value="read" ${s.sort === 'read' ? 'selected' : ''}>Recently read</option>
      </select>
    </div>
    <div id="grid"></div>
    <p class="small muted" style="margin-top:24px;text-align:center"><a href="/api/export.csv">Export CSV</a></p>`;

  const PAGE = 100;
  const bookCell = (b) => `<a href="#/book/${b.id}"><div class="coverwrap">${coverHTML(b)}${b.read_at ? '<span class="readmark" title="Read">✓</span>' : ''}</div>
           <div class="gt">${esc(b.title)}</div><div class="ga">${esc(b.authors)}</div></a>`;
  const counter = (n) => `${n} book${n === 1 ? '' : 's'}`;
  let run = 0;           // bumped on every reload so a slow older response is ignored
  let observer = null;
  const load = async () => {
    const mine = ++run;
    if (observer) observer.disconnect();
    const qs = (offset) => new URLSearchParams({
      owner: s.owner, tag: s.tag, sort: s.sort, missing_isbn: s.missing, read: s.read, limit: PAGE, offset,
    });
    let first;
    try { first = await apiList(`/api/books?${qs(0)}`); } catch (e) {
      if (mine !== run) return;
      $('#grid').innerHTML = errorHTML(e);
      $('#retry').onclick = load;
      return;
    }
    if (mine !== run) return;
    $('#libcount').textContent = counter(first.total);
    if (!first.items.length) {
      $('#grid').innerHTML = `<div class="empty"><div class="big">📭</div><p>No books here yet.</p>
           <p><a class="btn primary" href="#/scan">Scan a barcode</a></p></div>`;
      return;
    }
    $('#grid').innerHTML = `<div class="grid" id="gridItems">${first.items.map(bookCell).join('')}</div><div id="more" style="height:1px"></div>`;
    let loaded = first.items.length;
    let busy = false;
    observer = new IntersectionObserver(async (entries) => {
      if (busy || !entries.some((e) => e.isIntersecting) || loaded >= first.total) return;
      busy = true;
      try {
        const page = await apiList(`/api/books?${qs(loaded)}`);
        if (mine !== run) return;
        $('#gridItems').insertAdjacentHTML('beforeend', page.items.map(bookCell).join(''));
        loaded += page.items.length;
        if (!page.items.length) loaded = first.total;   // the library shrank; stop asking
      } catch { /* try again on the next scroll */ } finally { busy = false; }
      if (loaded >= first.total) observer.disconnect();
      else { observer.unobserve($('#more')); observer.observe($('#more')); }   // re-check in case the sentinel is still visible
    }, { rootMargin: '600px' });
    observer.observe($('#more'));
  };
  $('#ownerFilters').onclick = (e) => {
    const btn = e.target.closest('button');
    if (!btn) return;
    if ('missing' in btn.dataset) {
      s.missing = !s.missing;
      btn.classList.toggle('on', s.missing);
    } else if ('read' in btn.dataset) {
      s.read = s.read === btn.dataset.read ? '' : btn.dataset.read;
      $$('#ownerFilters button[data-read]').forEach((b) => b.classList.toggle('on', b.dataset.read === s.read));
    } else {
      s.owner = btn.dataset.owner;
      $$('#ownerFilters button[data-owner]').forEach((b) => b.classList.toggle('on', b === btn));
    }
    load();
  };
  $('#tag').onchange = (e) => { s.tag = e.target.value; load(); };
  $('#sort').onchange = (e) => { s.sort = e.target.value; load(); };
  load();
}
