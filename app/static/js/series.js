/* Series page: everything owned in a series, "You own 3 of 7", and the missing numbers. */
import { api } from './api.js';
import { bookItem, errorHTML } from './ui.js';
import { $, esc, toast, view } from './util.js';

export async function renderSeries(m) {
  const name = decodeURIComponent(m[1]);
  view.innerHTML = '<div class="empty"><div class="spinner"></div></div>';
  let s;
  try { s = await api(`/api/series?name=${encodeURIComponent(name)}`); } catch (e) {
    view.innerHTML = `<a class="back" href="#/library">‹ Library</a>${errorHTML(e)}`;
    $('#retry').onclick = () => renderSeries(m);
    return;
  }
  const own = s.owned_count;
  view.innerHTML = `
    <a class="back" href="#/library">‹ Library</a>
    <h1>${esc(s.name)}</h1>
    <div class="card"><strong>${s.total ? `You own ${own} of ${s.total}` : `You own ${s.owned_count} book${s.owned_count === 1 ? '' : 's'}`}</strong>
      ${s.owned_text ? `<div class="small muted">Numbers owned: ${esc(s.owned_text)}</div>` : ''}
      ${s.missing.length ? `<div class="small">Missing: ${s.missing.map((n) => `#${n}`).join(', ')}</div>` : ''}
      <form class="row" id="totalForm" style="margin-top:10px">
        <input type="number" id="total" min="0" max="1000" inputmode="numeric" aria-label="Books in this series" value="${s.total || ''}" placeholder="Books in series">
        <button class="btn" type="submit" style="flex:none">Save</button>
      </form></div>
    <div class="list" style="margin-top:12px">${s.books.map(bookItem).join('')}</div>`;
  $('#totalForm').onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api('/api/series', { method: 'PUT', json: { name: s.name, total: parseInt($('#total').value, 10) || 0 } });
      renderSeries(m);
    } catch (err) { toast(err.message, true); }
  };
}
