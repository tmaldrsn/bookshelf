/* Library view: filters live in the hash (so Back restores them), a Filters sheet keeps the row tidy on a phone,
   and the books can be shown as a grid, a list or a shelf of small covers. */
import { api, apiList } from './api.js';
import { CONFIG, loadConfig, state } from './state.js';
import { bookItem, coverHTML, errorHTML } from './ui.js';
import { $, $$, applyTheme, debounce, esc, store, toast, view } from './util.js';

const DEFAULTS = { owner: '', tag: '', sort: 'recent', missing: false, read: '', q: '', format: '', nocover: false, signed: false, first: false, condition: '', len: '', view: 'grid' };
const VIEWS = { grid: 'Grid', list: 'List', shelf: 'Shelf' };
const PAGE = 100;
const pageRange = (len) => ({ short: { max_pages: 299 }, medium: { min_pages: 300, max_pages: 500 }, long: { min_pages: 501 } }[len] || {});

/** The hash that reproduces these filters. Only what differs from the defaults is written. */
export function libraryHash(s) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(s)) {
    if (v === DEFAULTS[k] || v === '' || v === false) continue;
    p.set(k, v === true ? '1' : v);
  }
  const qs = p.toString();
  return `#/library${qs ? `?${qs}` : ''}`;
}

function readParams(params) {
  const s = { ...DEFAULTS };
  for (const k of Object.keys(DEFAULTS)) {
    if (!params.has(k)) continue;
    const v = params.get(k);
    s[k] = typeof DEFAULTS[k] === 'boolean' ? v === '1' || v === 'true' : v;
  }
  if (!VIEWS[s.view]) s.view = 'grid';
  return s;
}

const activeCount = (s) => ['tag', 'format', 'read'].filter((k) => s[k]).length + (s.missing ? 1 : 0) + (s.nocover ? 1 : 0) + (s.signed ? 1 : 0) + (s.first ? 1 : 0) + (s.condition ? 1 : 0) + (s.len ? 1 : 0)
  + (s.sort !== 'recent' ? 1 : 0);

export async function renderLibrary(_m, params) {
  await loadConfig();
  // A link with filters in it wins; plain "#/library" (the tab) keeps what you were last looking at.
  if (params && [...params.keys()].some((k) => k in DEFAULTS)) state.lib = readParams(params);
  else state.lib = { ...DEFAULTS, ...state.lib };
  const s = state.lib;
  const restore = state.restore;
  state.restore = null;
  history.replaceState(history.state, '', libraryHash(s));

  const options = (list, current, all) => `<option value="">${all}</option>`
    + list.map((v) => `<option ${v === current ? 'selected' : ''}>${esc(v)}</option>`).join('');
  view.innerHTML = `
    <div class="topbar"><h1>Library</h1><span class="stats" id="libcount" aria-live="polite"></span></div>
    <div class="row libbar">
      <input id="lq" type="search" placeholder="Filter this list" aria-label="Filter this list" autocomplete="off"
             value="${esc(s.q)}">
      <button class="btn" id="openSheet" aria-haspopup="dialog" style="flex:none">Filters<span class="badge" id="fcount"></span></button>
      <button class="btn" id="viewBtn" style="flex:none" aria-label="Change view"></button>
    </div>
    <button class="btn block" id="surprise" style="margin-bottom:10px">Surprise me: pick an unread book</button>
    <div class="filters" id="ownerFilters" role="group" aria-label="Owner">
      <button data-owner="" aria-pressed="${!s.owner}" class="${s.owner ? '' : 'on'}">Everyone</button>
      ${CONFIG.owners.map((o) => `<button data-owner="${esc(o)}" aria-pressed="${s.owner === o}" class="${s.owner === o ? 'on' : ''}">${esc(o)}</button>`).join('')}
    </div>
    <div id="grid"></div>
    <div class="sheet hidden" id="sheet" role="dialog" aria-modal="true" aria-label="Filters">
      <div class="sheetbody">
        <div class="sheethead"><h2>Filters</h2><button class="btn" id="closeSheet">Done</button></div>
        <label class="sf">Sort
          <select id="sort">
            <option value="recent">Recently added</option><option value="title">Title A–Z</option>
            <option value="author">Author A–Z</option><option value="series">Series</option>
            <option value="read">Recently read</option>
          </select></label>
        <label class="sf">Tag<select id="tag">${options(CONFIG.tags, s.tag, 'All tags')}</select></label>
        <label class="sf">Format<select id="format">${options(CONFIG.formats, s.format, 'Any format')}</select></label>
        <label class="sf">Read
          <select id="read"><option value="">Any</option><option value="read">Read</option><option value="unread">Unread</option></select></label>
        <label class="sf">Length<select id="len"><option value="">Any length</option><option value="short">Short (under 300 pages)</option>
          <option value="medium">Medium (300 to 500)</option><option value="long">Long (over 500)</option></select></label>
        <label class="sf">Condition<select id="condition">${options(CONFIG.conditions, s.condition, 'Any condition')}</select></label>
        <label class="check"><input type="checkbox" id="signed"> Signed</label>
        <label class="check"><input type="checkbox" id="first"> First printing</label>
        <label class="check"><input type="checkbox" id="missing"> Needs ISBN${CONFIG.missing_isbn ? ` (${CONFIG.missing_isbn})` : ''}</label>
        <label class="check"><input type="checkbox" id="nocover"> Needs a cover</label>
        <button class="btn block" id="resetFilters" style="margin-top:12px">Clear filters</button>
      </div>
    </div>
    <p class="small muted" style="margin-top:24px;text-align:center"><a href="#/wishlist">Wishlist${CONFIG.wishes ? ` (${CONFIG.wishes})` : ''}</a> · <a href="#/stats">Stats</a> · <a href="/api/export.csv">Export CSV</a> ·
      <button class="themebtn" id="themeBtn"></button></p>`;
  const themes = ['system', 'light', 'dark'];
  const showTheme = () => { $('#themeBtn').textContent = `Theme: ${store('theme') || 'system'}`; };
  $('#themeBtn').onclick = () => {
    const next = themes[(themes.indexOf(store('theme') || 'system') + 1) % 3];
    store('theme', next);
    applyTheme(next);
    showTheme();
  };
  showTheme();

  $('#sort').value = s.sort;
  $('#read').value = s.read;
  $('#missing').checked = s.missing;
  $('#nocover').checked = s.nocover;
  $('#signed').checked = s.signed;
  $('#len').value = s.len;
  $('#first').checked = s.first;

  // The tapped cover gets a name so the browser can animate it into the book page.
  view.onclick = (e) => {
    const img = e.target.closest('#gridItems a')?.querySelector('.cover');
    $$('.cover[style*="view-transition-name"]').forEach((c) => { c.style.viewTransitionName = ''; });
    if (img) img.style.viewTransitionName = 'cover';
  };
  const bookCell = (b) => `<a href="#/book/${b.id}"><div class="coverwrap">${coverHTML(b)}${b.read_at ? '<span class="readmark" title="Read">✓</span>' : ''}</div>
           <div class="gt">${esc(b.title)}</div><div class="ga">${esc(b.authors)}</div></a>`;
  const shelfCell = (b) => `<a href="#/book/${b.id}" aria-label="${esc(b.title)}">${coverHTML(b)}</a>`;
  const cellFor = () => (s.view === 'list' ? bookItem : s.view === 'shelf' ? shelfCell : bookCell);
  const wrapClass = () => (s.view === 'list' ? 'list' : s.view === 'shelf' ? 'shelf' : 'grid');
  const counter = (n) => `${n} book${n === 1 ? '' : 's'}`;

  let run = 0;           // bumped on every reload so a slow older response is ignored
  let observer = null;
  const sync = () => {
    $('#viewBtn').textContent = VIEWS[s.view];
    const n = activeCount(s);
    $('#fcount').textContent = n ? String(n) : '';
    $('#openSheet').setAttribute('aria-label', n ? `Filters, ${n} active` : 'Filters');
    history.replaceState(history.state, '', libraryHash(s));
  };

  const load = async (restoreTo = null) => {
    const mine = ++run;
    if (observer) observer.disconnect();
    sync();
    const qs = (offset, limit) => new URLSearchParams({
      owner: s.owner, tag: s.tag, sort: s.sort, missing_isbn: s.missing, read: s.read, q: s.q, format: s.format,
      no_cover: s.nocover, ...pageRange(s.len), signed: s.signed, first_printing: s.first, condition: s.condition, limit, offset,
    });
    let first;
    try { first = await apiList(`/api/books?${qs(0, Math.max(PAGE, restoreTo?.loaded || 0))}`); } catch (e) {
      if (mine !== run) return;
      $('#grid').innerHTML = errorHTML(e);
      $('#retry').onclick = () => load();
      return;
    }
    if (mine !== run) return;
    $('#libcount').textContent = counter(first.total);
    state.libLoaded = first.items.length;
    if (!first.items.length) {
      $('#grid').innerHTML = `<div class="empty"><p>${activeCount(s) || s.q || s.owner ? 'No books match these filters.' : 'No books here yet.'}</p>
           <p><a class="btn primary" href="#/scan">Scan a barcode</a></p></div>`;
      return;
    }
    const cell = cellFor();
    $('#grid').innerHTML = `<div class="${wrapClass()}" id="gridItems">${first.items.map(cell).join('')}</div><div id="more" style="height:1px"></div>`;
    if (restoreTo) window.scrollTo(0, restoreTo.y);
    let loaded = first.items.length;
    let busy = false;
    observer = new IntersectionObserver(async (entries) => {
      if (busy || !entries.some((e) => e.isIntersecting) || loaded >= first.total) return;
      busy = true;
      try {
        const page = await apiList(`/api/books?${qs(loaded, PAGE)}`);
        if (mine !== run) return;
        $('#gridItems').insertAdjacentHTML('beforeend', page.items.map(cell).join(''));
        loaded += page.items.length;
        state.libLoaded = loaded;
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
    s.owner = btn.dataset.owner;
    $$('#ownerFilters button').forEach((b) => {
      b.classList.toggle('on', b === btn);
      b.setAttribute('aria-pressed', String(b === btn));
    });
    load();
  };
  $('#lq').oninput = debounce((e) => { s.q = e.target.value.trim(); load(); }, 200);
  const bind = (id, key, get = (el) => el.value) => { $(id).onchange = (e) => { s[key] = get(e.target); load(); }; };
  bind('#sort', 'sort');
  bind('#tag', 'tag');
  bind('#format', 'format');
  bind('#read', 'read');
  bind('#missing', 'missing', (el) => el.checked);
  bind('#nocover', 'nocover', (el) => el.checked);
  bind('#signed', 'signed', (el) => el.checked);
  bind('#first', 'first', (el) => el.checked);
  bind('#condition', 'condition');
  bind('#len', 'len');
  $('#surprise').onclick = async () => {
    const p = new URLSearchParams({ owner: s.owner, tag: s.tag, format: s.format, ...pageRange(s.len) });
    try {
      const book = await api(`/api/random?${p}`);
      location.hash = `#/book/${book.id}`;
    } catch (e) { toast(e.message === 'No unread book matches' ? 'No unread book matches these filters' : e.message, true); }
  };
  $('#viewBtn').onclick = () => {
    const order = Object.keys(VIEWS);
    s.view = order[(order.indexOf(s.view) + 1) % order.length];
    load();
  };
  const sheet = $('#sheet');
  const setSheet = (open) => {
    sheet.classList.toggle('hidden', !open);
    $('#openSheet').setAttribute('aria-expanded', String(open));
    if (open) $('#closeSheet').focus(); else $('#openSheet').focus();
  };
  $('#openSheet').onclick = () => setSheet(true);
  $('#closeSheet').onclick = () => setSheet(false);
  sheet.onclick = (e) => { if (e.target === sheet) setSheet(false); };
  sheet.onkeydown = (e) => { if (e.key === 'Escape') setSheet(false); };
  $('#resetFilters').onclick = () => {
    Object.assign(s, { ...DEFAULTS, owner: s.owner, q: s.q, view: s.view });
    $('#sort').value = 'recent'; $('#tag').value = ''; $('#format').value = ''; $('#read').value = '';
    $('#missing').checked = false; $('#nocover').checked = false;
    $('#signed').checked = false; $('#first').checked = false; $('#condition').value = ''; $('#len').value = '';
    load();
  };
  load(restore);
}
