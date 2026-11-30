/* Add and Edit views, and the shared book form. */
import { api } from './api.js';
import { CONFIG, loadConfig, state } from './state.js';
import { coverHTML, errorHTML, ownerOptions } from './ui.js';
import { $, esc, filePicker, ICON_CAMERA, isbnProblem, shrink, store, toast, view } from './util.js';

// ---------- Add / Edit ----------

const EMPTY = {
  title: '', subtitle: '', authors: '', isbn13: '', isbn10: '', publisher: '', published_year: '',
  series: '', series_number: '', edition: '', format: '', page_count: null, description: '',
  owner: '', location: '', tags: [], notes: '', cover_url: '', copies: 1,
  price: '', purchased_at: '', purchased_from: '', condition: '', signed: 0, first_printing: 0,
};

function bookForm(b) {
  const f = (name, label, attrs = '') => `<div class="field"><label for="f_${name}">${label}</label>
      <input type="text" id="f_${name}" name="${name}" value="${esc(b[name] ?? '')}" ${attrs}></div>`;
  return `
  <form class="form" id="bookForm" autocomplete="off">
    <div class="row" style="align-items:flex-start;margin-bottom:12px">
      <div style="flex:none" id="coverPrev">${coverHTML(b)}</div>
      <div>${f('title', 'Title *', 'required')}</div>
    </div>
    ${f('subtitle', 'Subtitle')}
    ${f('authors', 'Author(s)', 'placeholder="Separate with commas"')}
    <div class="grid2">${f('series', 'Series')}${f('series_number', 'Series #', 'inputmode="decimal"')}</div>
    <div class="field"><label for="f_edition">Special edition details</label>
      <input type="text" id="f_edition" name="edition" value="${esc(b.edition)}"
             placeholder="e.g. Signed first edition, Folio Society, sprayed edges">
    </div>
    <div class="grid2">
      <div class="field"><label for="f_owner">Owner</label><select id="f_owner" name="owner">${ownerOptions(b.owner)}</select></div>
      <div class="field"><label for="f_format">Format</label><select id="f_format" name="format">
        <option value="">—</option>${CONFIG.formats.map((x) => `<option ${x === b.format ? 'selected' : ''}>${esc(x)}</option>`).join('')}
      </select></div>
    </div>
    <div class="field"><label for="f_copies">Copies</label>
      <input type="number" id="f_copies" name="copies" min="1" value="${esc(b.copies || 1)}" inputmode="numeric"></div>
    <div class="field"><label for="f_tags">Tags</label>
      <input type="text" id="f_tags" name="tags" value="${esc((b.tags || []).join(', '))}" placeholder="fantasy, to-read, gift">
      <div class="hint" id="tagSuggest">${CONFIG.tags.slice(0, 12).map((t) => `<button type="button" class="chip" data-tag="${esc(t)}" style="border:0;cursor:pointer">+ ${esc(t)}</button>`).join('')}</div>
    </div>
    <div class="grid2">${f('isbn13', 'ISBN-13', 'inputmode="numeric"')}${f('isbn10', 'ISBN-10')}</div>
    <div class="hint" id="isbnHint" role="status" aria-live="polite"></div>
    <div class="hint" id="editionHint"></div>
    <div class="grid2">${f('publisher', 'Publisher')}${f('published_year', 'Year', 'inputmode="numeric"')}</div>
    <div class="grid2">
      <div class="field"><label for="f_page_count">Pages</label>
        <input type="number" id="f_page_count" name="page_count" value="${esc(b.page_count ?? '')}" inputmode="numeric"></div>
      ${f('cover_url', 'Cover image URL', 'type="url"')}
    </div>
    <details class="field purchase" ${b.price || b.purchased_at || b.purchased_from || b.condition || b.signed || b.first_printing ? 'open' : ''}>
      <summary>Purchase and condition</summary>
      <div class="grid2">${f('price', 'Price', 'inputmode="decimal" placeholder="12.99"')}
        <div class="field"><label for="f_purchased_at">Bought on</label>
          <input type="date" id="f_purchased_at" name="purchased_at" value="${esc(b.purchased_at)}"></div></div>
      ${f('purchased_from', 'Bought from', 'placeholder="Shop, site or person"')}
      <div class="field"><label for="f_condition">Condition</label><select id="f_condition" name="condition">
        <option value="">—</option>${CONFIG.conditions.map((x) => `<option ${x === b.condition ? 'selected' : ''}>${esc(x)}</option>`).join('')}
      </select></div>
      <label class="check"><input type="checkbox" name="signed" ${b.signed ? 'checked' : ''}> Signed</label>
      <label class="check"><input type="checkbox" name="first_printing" ${b.first_printing ? 'checked' : ''}> First printing</label>
    </details>
    <div class="field"><label for="f_notes">Notes</label><textarea id="f_notes" name="notes">${esc(b.notes)}</textarea></div>
    <div class="field"><label for="f_description">Description</label><textarea id="f_description" name="description">${esc(b.description)}</textarea></div>
    <div class="sticky-actions"><button class="btn primary block big" type="submit">Save book</button></div>
  </form>`;
}

function wireForm(onSubmit) {
  const form = $('#bookForm');
  $('#tagSuggest').onclick = (e) => {
    const tag = e.target.dataset.tag;
    if (!tag) return;
    const input = form.tags;
    const tags = input.value.split(',').map((t) => t.trim()).filter(Boolean);
    if (!tags.includes(tag)) tags.push(tag);
    input.value = tags.join(', ');
  };
  const checkIsbns = () => {
    const msgs = [['isbn13', 13, 'ISBN-13'], ['isbn10', 10, 'ISBN-10']]
      .map(([name, kind, label]) => { const p = isbnProblem(form[name].value, kind); return p && `${label}: ${p}`; })
      .filter(Boolean);
    $('#isbnHint').innerHTML = msgs.map((m) => `<span style="color:var(--bad,#b3261e)">${esc(m)}</span>`).join('<br>');
  };
  form.isbn13.addEventListener('input', checkIsbns);
  form.isbn10.addEventListener('input', checkIsbns);
  form.cover_url.addEventListener('change', () => {
    $('#coverPrev').innerHTML = coverHTML({ cover: form.cover_url.value, title: form.title.value });
  });
  form.onsubmit = async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    data.tags = data.tags.split(',').map((t) => t.trim()).filter(Boolean);
    data.page_count = data.page_count ? parseInt(data.page_count, 10) : null;
    data.copies = parseInt(data.copies, 10) || 1;
    data.signed = form.signed.checked;
    data.first_printing = form.first_printing.checked;
    if (data.owner) store('lastOwner', data.owner);
    const btn = form.querySelector('[type=submit]');
    btn.disabled = true;
    try { await onSubmit(data); } catch (err) { toast(err.message, true); } finally { btn.disabled = false; }
  };
}

const EDITION_FIELDS = ['isbn13', 'isbn10', 'publisher', 'published_year', 'page_count'];
let lookupFilled = { values: {}, tags: [] };   // what the last autofill put in, so the next one can undo it

/** Remove what the previous autofill added, unless the user has edited it since. */
function clearLookupFill(form) {
  for (const [k, v] of Object.entries(lookupFilled.values)) {
    const el = form.elements[k];
    if (el && el.value === String(v)) el.value = '';
  }
  if (lookupFilled.tags.length && form.tags) {
    const drop = new Set(lookupFilled.tags);
    form.tags.value = form.tags.value.split(',').map((t) => t.trim()).filter((t) => t && !drop.has(t)).join(', ');
  }
  lookupFilled = { values: {}, tags: [] };
}

function fillForm(b, { maybeOtherEdition = false } = {}) {
  const form = $('#bookForm');
  clearLookupFill(form);
  for (const [k, v] of Object.entries(b)) {
    const el = form.elements[k];
    if (!el || v == null || v === '') continue;
    if (k === 'tags') {
      const have = el.value.split(',').map((t) => t.trim()).filter(Boolean);
      lookupFilled.tags = v.filter((t) => !have.includes(t));
      el.value = [...new Set([...have, ...v])].join(', ');
    } else if (el.tagName === 'SELECT') {
      if (![...el.options].some((o) => o.value === v)) el.add(new Option(v, v));
      el.value = v;
    } else {
      el.value = v;
      lookupFilled.values[k] = v;
    }
  }
  $('#coverPrev').innerHTML = coverHTML({ cover: b.cover_url, title: b.title });
  const filledEdition = maybeOtherEdition && EDITION_FIELDS.some((k) => k in lookupFilled.values);
  $('#editionHint').textContent = filledEdition
    ? 'ISBN, publisher, year and pages are from a title search and may belong to another edition. Scan the barcode of your copy to be sure.'
    : '';
}

export async function renderAdd(_m, params) {
  await loadConfig();
  const draft = { ...EMPTY, owner: store('lastOwner') || '', ...(state.draft || {}) };
  state.draft = null;
  view.innerHTML = `
    <h1>Add a book</h1>
    <div class="card" style="margin-bottom:16px">
      <label class="small muted" for="lq" style="font-weight:600">Autofill from Google Books / Open Library</label>
      <div class="row" style="margin-top:6px">
        <input id="lq" type="search" placeholder="Title, author, or ISBN" enterkeyhint="search" value="${esc(params.get('q') || '')}">
        <button class="btn" id="lgo" style="flex:none">Find</button>
      </div>
      <div id="cands" class="candidates"></div>
    </div>
    ${bookForm(draft)}`;

  const lookupRun = async () => {
    const q = $('#lq').value.trim();
    if (!q) return;
    const cands = $('#cands');
    cands.innerHTML = '<div class="spinner"></div>';
    try {
      const found = await api(`/api/lookup?q=${encodeURIComponent(q)}`);
      cands.innerHTML = found.length ? found.map((c, i) => `<button type="button" class="item" data-i="${i}">
          ${coverHTML({ cover: c.cover_url, title: c.title })}
          <div class="meta"><div class="title">${esc(c.title)}</div><div class="authors">${esc(c.authors)}</div>
          <div class="small muted">${esc([c.publisher, c.published_year, c.isbn13].filter(Boolean).join(' · '))}</div></div>
        </button>`).join('') : '<p class="muted small">Nothing found. Fill in the form by hand.</p>';
      cands.onclick = (e) => {
        const btn = e.target.closest('[data-i]');
        if (!btn) return;
        const c = found[+btn.dataset.i];
        fillForm({ ...c, tags: (c.categories || []).slice(0, 2).map((t) => t.toLowerCase()) },
          { maybeOtherEdition: !/^[\dXx\s-]{10,17}$/.test(q) });
        cands.innerHTML = '<p class="small" style="color:var(--good);font-weight:600">✓ Filled in. Check the details, then save.</p>';
      };
    } catch (err) { cands.innerHTML = `<p class="muted small">${esc(err.message)}</p>`; }
  };
  $('#lgo').onclick = lookupRun;
  $('#lq').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); lookupRun(); } });
  if (params.get('q') && !draft.title) lookupRun();

  wireForm(async (data) => {
    // Warn about duplicates before saving (same ISBN = same edition; a different ISBN is another edition).
    const qs = new URLSearchParams({ title: data.title, authors: data.authors, isbn13: data.isbn13, isbn10: data.isbn10 });
    const dup = await api(`/api/duplicates?${qs}`);
    const who = (d) => `“${d.title}”${d.owner ? ` (${d.owner})` : ''}`;
    if (dup.duplicates.length && !confirm(`You already have ${who(dup.duplicates[0])}. Add it anyway?`)) return;
    if (!dup.duplicates.length && dup.other_editions.length
        && !confirm(`You own a different edition: ${who(dup.other_editions[0])}. Add this edition too?`)) return;
    const book = await api('/api/books', { json: data });
    toast(book.isbn_warning || 'Book added', !!book.isbn_warning);
    location.hash = `#/book/${book.id}`;
  });
}

export async function renderEdit(m) {
  await loadConfig();
  let b;
  try { b = await api(`/api/books/${m[1]}`); } catch (e) {
    view.innerHTML = `<a class="back" href="#/library">‹ Library</a>${errorHTML(e)}`;
    $('#retry').onclick = () => renderEdit(m);
    return;
  }
  view.innerHTML = `
    <a class="back" href="#/book/${b.id}">‹ Cancel</a>
    <div class="topbar"><h1>Edit book</h1>
      <button class="btn" id="coverPhoto" style="flex:none">${ICON_CAMERA} Cover photo</button></div>
    ${bookForm(b)}`;
  wireForm(async (data) => {
    const saved = await api(`/api/books/${b.id}`, { method: 'PUT', json: data });
    toast(saved.isbn_warning || 'Saved', !!saved.isbn_warning);
    location.hash = `#/book/${b.id}`;
  });
  $('#coverPhoto').onclick = () => filePicker(async (file) => {
    const fd = new FormData();
    fd.append('image', await shrink(file, 1600), 'cover.jpg');
    try {
      const updated = await api(`/api/books/${b.id}/cover`, { method: 'POST', body: fd });
      $('#coverPrev').innerHTML = coverHTML(updated);
      $('#bookForm').cover_url.value = '';
      toast('Cover updated');
    } catch (e) { toast(e.message, true); }
  });
}
