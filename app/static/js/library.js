/* Library view. */
import { api } from './api.js';
import { CONFIG, loadConfig, state } from './state.js';
import { coverHTML } from './ui.js';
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
        <option value="read" ${s.sort === 'read' ? 'selected' : ''}>Recently read</option>
      </select>
    </div>
    <div id="grid"></div>
    <p class="small muted" style="margin-top:24px;text-align:center"><a href="/api/export.csv">Export CSV</a></p>`;

  const load = async () => {
    const qs = new URLSearchParams({ owner: s.owner, tag: s.tag, sort: s.sort, missing_isbn: s.missing, read: s.read });
    const books = await api(`/api/books?${qs}`);
    $('#libcount').textContent = `${books.length} book${books.length === 1 ? '' : 's'}`;
    $('#grid').innerHTML = books.length
      ? `<div class="grid">${books.map((b) => `<a href="#/book/${b.id}"><div class="coverwrap">${coverHTML(b)}${b.read_at ? '<span class="readmark" title="Read">✓</span>' : ''}</div>
           <div class="gt">${esc(b.title)}</div><div class="ga">${esc(b.authors)}</div></a>`).join('')}</div>`
      : `<div class="empty"><div class="big">📭</div><p>No books here yet.</p>
           <p><a class="btn primary" href="#/scan">Scan a barcode</a></p></div>`;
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
