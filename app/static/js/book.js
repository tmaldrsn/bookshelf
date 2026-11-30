/* Book detail view. */
import { api } from './api.js';
import { state } from './state.js';
import { chips, coverHTML, errorHTML } from './ui.js';
import { $, esc, filePicker, localDate, shrink, toast, todayISO, view } from './util.js';

// ---------- Book detail ----------

/** Each author name is a link to everything owned by them. */
function authorLinks(authors) {
  return (authors || '').split(/\s*(?:,|&|;|\band\b)\s*/).filter(Boolean)
    .map((a) => `<a href="#/library?q=${encodeURIComponent(a)}">${esc(a)}</a>`).join(', ');
}

function loanCard(b) {
  if (b.loan) {
    const l = b.loan;
    return `<div class="card loancard ${l.overdue ? 'overdue' : ''}"><div class="readrow">
        <div><strong>Lent to ${esc(l.borrower)}</strong>
          <div class="small muted">since ${esc(l.lent_at)} · ${l.days_out} day${l.days_out === 1 ? '' : 's'}${l.overdue ? ' · overdue' : ''}</div></div>
        <button class="btn primary" id="returnBtn" style="flex:none">Returned</button></div></div>`;
  }
  return `<form class="card form hidden" id="lendForm"><div class="field" style="margin:0"><label for="borrower">Lend to</label>
      <input type="text" id="borrower" list="borrowerList" required autocomplete="off"><datalist id="borrowerList"></datalist></div>
      <div class="actions"><button class="btn primary" type="submit">Lend it</button><button class="btn" type="button" id="lendCancel">Cancel</button></div></form>`;
}

export async function renderBook(m, _params, root = view) {
  let b;
  try { b = await api(`/api/books/${m[1]}`); } catch (e) {
    root.innerHTML = `<a class="back" href="#/library">‹ Library</a>${errorHTML(e)}`;
    $('#retry').onclick = () => renderBook(m, null, root);
    return;
  }
  const fact = (label, value) => (value ? `<dt>${label}</dt><dd>${esc(value)}</dd>` : '');
  root.innerHTML = `
    <div class="bookbar">
      <a class="back" href="#/library" id="backLink">‹ Back</a>
      <span class="bookbar-actions">
        <a class="btn" href="#/book/${b.id}/edit">Edit</a>
        <span class="menuwrap">
          <button class="btn" id="moreBtn" aria-haspopup="menu" aria-expanded="false" aria-label="More actions">⋯</button>
          <div class="menu hidden" id="moreMenu" role="menu">
            <a role="menuitem" href="#/scan?book=${b.id}">${b.isbn13 || b.isbn10 ? 'Re-scan barcode' : 'Scan barcode'}</a>
            ${b.loan ? '' : '<button role="menuitem" id="lendBtn">Lend this book</button>'}
            <button role="menuitem" id="takePhoto">Take cover photo</button>
            <button role="menuitem" id="uploadPhoto">Upload cover photo</button>
            <button role="menuitem" id="del" class="dangertext">Delete book</button>
          </div>
        </span>
      </span>
    </div>
    <div class="detail-head">
      <div class="covername">${coverHTML(b)}</div>
      <div>
        <h1>${esc(b.title)}</h1>
        ${b.subtitle ? `<p class="muted">${esc(b.subtitle)}</p>` : ''}
        <p><strong>${authorLinks(b.authors)}</strong></p>
        <div>${chips(b)}</div>
        <div style="margin-top:4px">${b.tags.map((t) => `<span class="chip">#${esc(t)}</span>`).join('')}</div>
      </div>
    </div>
    <div class="card"><dl class="facts">
      ${fact('Edition', b.edition)}
      ${b.series ? `<dt>Series</dt><dd><a href="#/series/${encodeURIComponent(b.series)}">${esc([b.series, b.series_number && `#${b.series_number}`].filter(Boolean).join(' '))}</a></dd>` : ''}
      ${fact('Owner', b.owner)}
      ${fact('Format', b.format)}
      ${fact('Publisher', b.publisher)}
      ${fact('Published', b.published_year)}
      ${fact('Pages', b.page_count)}
      ${fact('ISBN-13', b.isbn13)}
      ${fact('ISBN-10', b.isbn10)}
      ${fact('Condition', b.condition)}
      ${fact('Price', b.price && `${b.price}`)}
      ${fact('Bought', [b.purchased_at, b.purchased_from && `from ${b.purchased_from}`].filter(Boolean).join(' '))}
      ${fact('Copies', b.copies > 1 ? b.copies : '')}
      ${fact('Added', localDate(b.created_at))}
    </dl></div>
    ${loanCard(b)}
    <div class="card readcard">
      <div class="readrow">
        <div><strong>${b.read_at ? '✓ Read' : 'Not read yet'}</strong></div>
        <button class="btn ${b.read_at ? '' : 'primary'}" id="toggleRead" style="flex:none">${b.read_at ? 'Mark unread' : 'Mark as read'}</button>
      </div>
      ${b.read_at ? `<div class="field" style="margin:10px 0 0"><label for="readAt">Finished on</label>
        <input type="date" id="readAt" value="${esc(b.read_at)}" max="${todayISO()}"></div>` : ''}
    </div>
    ${b.notes ? `<h2>Notes</h2><div class="card description">${esc(b.notes)}</div>` : ''}
    ${b.description ? `<h2>Description</h2><div class="card small">
        <div class="description clamp" id="desc">${esc(b.description)}</div>
        <button class="linkbtn hidden" id="descMore" aria-expanded="false">More</button></div>` : ''}`;
  // The long description starts folded to a few lines; "More" only appears when there is something to unfold.
  const desc = $('#desc');
  if (desc && desc.scrollHeight > desc.clientHeight + 2) {
    $('#descMore').classList.remove('hidden');
    $('#descMore').onclick = (e) => {
      const open = desc.classList.toggle('clamp') === false;
      e.target.textContent = open ? 'Less' : 'More';
      e.target.setAttribute('aria-expanded', String(open));
    };
  }
  const menu = $('#moreMenu');
  const moreBtn = $('#moreBtn');
  const setMenu = (open) => {
    menu.classList.toggle('hidden', !open);
    moreBtn.setAttribute('aria-expanded', String(open));   // captured, so a late click after leaving the page is harmless
  };
  moreBtn.onclick = (e) => { e.stopPropagation(); setMenu(menu.classList.contains('hidden')); };
  menu.onclick = () => setMenu(false);
  document.addEventListener('click', () => setMenu(false), { once: true });
  root.onkeydown = (e) => { if (e.key === 'Escape') { setMenu(false); moreBtn.focus(); } };
  // Back goes to the previous screen inside the app; opened directly, it goes to the Library instead of leaving.
  $('#backLink').onclick = (e) => { if (state.nav > 0) { e.preventDefault(); history.back(); } };
  const sendPhoto = async (file) => {
    const fd = new FormData();
    fd.append('image', await shrink(file, 1600), 'cover.jpg');
    try {
      await api(`/api/books/${b.id}/cover`, { method: 'POST', body: fd });
      toast('Photo saved');
      renderBook(m, null, root);
    } catch (e) { toast(e.message, true); }
  };
  const setRead = async (read_at) => {
    try {
      await api(`/api/books/${b.id}`, { method: 'PUT', json: { read_at } });
      toast(read_at ? 'Marked as read' : 'Marked unread');
      renderBook(m, null, root);
    } catch (e) { toast(e.message, true); }
  };
  $('#toggleRead').onclick = () => setRead(b.read_at ? '' : todayISO());
  if ($('#readAt')) $('#readAt').onchange = (e) => { if (e.target.value) setRead(e.target.value); };
  if ($('#returnBtn')) {
    $('#returnBtn').onclick = async () => {
      try { await api(`/api/loans/${b.loan.id}/return`, { method: 'POST' }); toast('Marked as returned'); renderBook(m, null, root); } catch (e) { toast(e.message, true); }
    };
  }
  if ($('#lendBtn')) {
    $('#lendBtn').onclick = async () => {
      $('#lendForm').classList.remove('hidden');
      $('#borrower').focus();
      try { $('#borrowerList').innerHTML = (await api('/api/loans')).borrowers.map((n) => `<option value="${esc(n)}">`).join(''); } catch { /* optional */ }
    };
    $('#lendCancel').onclick = () => $('#lendForm').classList.add('hidden');
    $('#lendForm').onsubmit = async (e) => {
      e.preventDefault();
      try {
        await api(`/api/books/${b.id}/lend`, { json: { borrower: $('#borrower').value } });
        toast('Lent out');
        renderBook(m, null, root);
      } catch (err) { toast(err.message, true); }
    };
  }
  $('#takePhoto').onclick = () => filePicker(sendPhoto);
  $('#uploadPhoto').onclick = () => filePicker(sendPhoto, { capture: false });
  $('#del').onclick = async () => {
    if (!confirm(`Delete “${b.title}” from your library?`)) return;
    try {
      await api(`/api/books/${b.id}`, { method: 'DELETE' });
      toast('Deleted');
      location.hash = '#/library';
    } catch (e) { toast(e.message, true); }
  };
}
