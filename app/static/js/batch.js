/* Batch scan mode (B31): the camera stays open, every scan joins a queue, and the queue is reviewed and saved at the end.
   Each row can update an existing record, add a new book, or be skipped. Owner rule 4 applies to updates: the server
   only overwrites edition fields and fills blanks. */
import { api } from './api.js';
import { state } from './state.js';
import { ownerOptions } from './ui.js';
import { $, $$, esc, store, toast } from './util.js';

const short = (t, n = 34) => (t.length > n ? `${t.slice(0, n - 2)}…` : t);

/** The default action for a freshly scanned code, and the choices to offer for it. */
export function plan(data) {
  const choices = [];
  let action = 'skip';
  let note = '';
  if (data.exact.length) {
    note = `Already in your library${data.exact[0].owner ? ` (${data.exact[0].owner})` : ''}`;
  } else {
    data.candidates.forEach((c) => choices.push({ value: `update:${c.id}`, label: `Update “${short(c.title)}”` }));
    if (data.found) choices.push({ value: 'add', label: 'Add as a new book' });
    action = choices.length ? choices[0].value : 'skip';
    if (!data.found && !data.candidates.length) note = 'No online match. Add it by hand later.';
    if (data.other_editions.length) note = `You own another edition: ${short(data.other_editions[0].title)}`;
  }
  choices.push({ value: 'skip', label: 'Skip' });
  return { action, choices, note };
}

export function createBatch(container) {
  const queue = state.batch = state.batch || [];
  let saving = false;

  const render = () => {
    if (!queue.length) { container.innerHTML = ''; return; }
    container.innerHTML = `<h2>Scanned (${queue.length})</h2>
      <div class="card">${queue.map((q, i) => `<div class="batchrow" data-i="${i}">
          <div class="batchinfo"><strong>${esc(q.data ? q.data.book.title || 'Unknown title' : 'Looking up…')}</strong>
            <div class="small muted">${esc(q.isbn)}${q.data && q.data.book.authors ? ` · ${esc(q.data.book.authors)}` : ''}</div>
            ${q.note ? `<div class="small muted">${esc(q.note)}</div>` : ''}
            ${q.error ? `<div class="small" style="color:var(--bad)">${esc(q.error)}</div>` : ''}</div>
          ${q.data ? `<select data-act aria-label="What to do with ${esc(q.data.book.title || q.isbn)}">${q.choices.map((c) =>
    `<option value="${esc(c.value)}" ${c.value === q.action ? 'selected' : ''}>${esc(c.label)}</option>`).join('')}</select>` : '<span class="spinner"></span>'}
          <button class="btn" data-remove aria-label="Remove from the queue" style="flex:none">×</button></div>`).join('')}</div>
      <div class="field"><label for="batchOwner">Owner for new books</label>
        <select id="batchOwner">${ownerOptions(store('lastOwner') || '')}</select></div>
      <button class="btn primary block big" id="saveBatch">Save ${queue.filter((q) => q.action && q.action !== 'skip').length} of ${queue.length}</button>`;
    $$('.batchrow', container).forEach((row) => {
      const q = queue[Number(row.dataset.i)];
      row.querySelector('[data-remove]').onclick = () => { queue.splice(queue.indexOf(q), 1); render(); };
      const sel = row.querySelector('[data-act]');
      if (sel) sel.onchange = () => { q.action = sel.value; $('#saveBatch').textContent = `Save ${queue.filter((x) => x.action && x.action !== 'skip').length} of ${queue.length}`; };
    });
    $('#saveBatch').onclick = save;
  };

  async function add(isbn) {
    if (queue.some((q) => q.isbn === isbn)) { toast('Already in the queue'); return; }
    const item = { isbn, data: null, action: 'skip', choices: [], note: '', error: '' };
    queue.push(item);
    render();
    try {
      item.data = await api(`/api/isbn/${encodeURIComponent(isbn)}`);
      Object.assign(item, plan(item.data));
    } catch (e) {
      item.error = e.message;
      item.data = { book: { title: '', authors: '' }, exact: [], candidates: [], other_editions: [], found: false };
      item.choices = [{ value: 'skip', label: 'Skip' }];
    }
    render();
  }

  async function save() {
    if (saving) return;
    saving = true;
    const owner = $('#batchOwner').value;
    if (owner) store('lastOwner', owner);
    $('#saveBatch').disabled = true;
    let updated = 0;
    let added = 0;
    for (const q of [...queue]) {
      if (!q.data || q.action === 'skip') continue;
      try {
        if (q.action === 'add') {
          const { categories, source, ...book } = q.data.book;   // eslint-disable-line no-unused-vars
          await api('/api/books', { json: { ...book, owner } });
          added += 1;
        } else if (q.action.startsWith('update:')) {
          await api(`/api/books/${q.action.slice(7)}/apply-isbn`, { json: { isbn: q.isbn } });
          updated += 1;
        }
        queue.splice(queue.indexOf(q), 1);
      } catch (e) { q.error = e.message; }
    }
    saving = false;
    toast(`Saved: ${added} added, ${updated} updated${queue.length ? `, ${queue.length} left` : ''}`, queue.some((q) => q.error));
    render();
  }

  render();
  return { add, size: () => queue.length };
}
