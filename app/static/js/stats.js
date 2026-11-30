/* Stats page and the yearly reading goal. */
import { api } from './api.js';
import { CONFIG, loadConfig } from './state.js';
import { errorHTML } from './ui.js';
import { $, esc, toast, view } from './util.js';

const bars = (title, rows, link) => {
  if (!rows.length) return '';
  const top = Math.max(...rows.map((r) => r.count));
  return `<h2>${title}</h2><div class="card">${rows.map((r) => `<div class="statrow">
      <span>${link ? `<a href="${link(r.name)}">${esc(r.name)}</a>` : esc(r.name)}</span>
      <div class="bar" aria-hidden="true"><span style="width:${Math.round((100 * r.count) / top)}%"></span></div>
      <span class="n">${r.count}</span></div>`).join('')}</div>`;
};

export async function renderStats() {
  view.innerHTML = '<div class="empty"><div class="spinner"></div></div>';
  let s;
  try { s = await api('/api/stats'); } catch (e) {
    view.innerHTML = `<a class="back" href="#/library">‹ Library</a>${errorHTML(e)}`;
    $('#retry').onclick = renderStats;
    return;
  }
  const thisYear = s.years.find((y) => y.year === String(s.this_year)) || { books: 0, pages: 0 };
  const pct = s.goal ? Math.min(100, Math.round((100 * thisYear.books) / s.goal)) : 0;
  view.innerHTML = `
    <a class="back" href="#/library">‹ Library</a>
    <h1>Stats</h1>
    <p class="stats">${s.total} book${s.total === 1 ? '' : 's'} · ${s.read} read</p>
    <div class="card">
      <strong>${s.this_year} reading goal</strong>
      ${s.goal ? `<div>${thisYear.books} of ${s.goal} books (${pct}%)</div>
        <div class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="${s.goal}" aria-valuenow="${Math.min(thisYear.books, s.goal)}"
             aria-label="Reading goal"><span style="width:${pct}%"></span></div>` : '<div class="muted small">No goal set yet</div>'}
      <form class="row" id="goalForm" style="margin-top:10px">
        <input type="number" id="goal" min="0" max="1000" inputmode="numeric" aria-label="Books to read this year" value="${s.goal || ''}"
               placeholder="Books this year">
        <button class="btn" type="submit" style="flex:none">Set goal</button>
      </form>
    </div>
    ${s.years.length ? `<h2>Read per year</h2><div class="card">${s.years.map((y) => `<div class="statrow">
        <span>${y.year}</span><span>${y.books} book${y.books === 1 ? '' : 's'}</span>
        <span class="n">${y.pages ? `${y.pages.toLocaleString()} pp` : ''}</span></div>`).join('')}</div>` : ''}
    ${bars('By owner', s.owners, (n) => `#/library?owner=${encodeURIComponent(n)}`)}
    ${bars('By format', s.formats, (n) => `#/library?format=${encodeURIComponent(n)}`)}
    ${bars('By decade published', s.decades)}
    ${bars('Top authors', s.authors, (n) => `#/library?q=${encodeURIComponent(n)}`)}
    ${bars('Top tags', s.tags, (n) => `#/library?tag=${encodeURIComponent(n)}`)}`;
  $('#goalForm').onsubmit = async (e) => {
    e.preventDefault();
    const goal = parseInt($('#goal').value, 10) || 0;
    try {
      await api('/api/goal', { method: 'PUT', json: { goal } });
      CONFIG.goal = goal;
      await loadConfig();
      toast(goal ? 'Goal saved' : 'Goal cleared');
      renderStats();
    } catch (err) { toast(err.message, true); }
  };
}
