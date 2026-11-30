/* Scan view: camera, photo and typed-ISBN lookups, and the scan result card. */
import { api } from './api.js';
import { state } from './state.js';
import { wishBanner, wireWishButtons } from './wishlist.js';
import { createBatch } from './batch.js';
import { cameraControls, setTorch, setZoom, cameraMessage, stopCamera, startScanner, decodePhoto, onCameraResume } from './scanner.js';
import { bookItem, coverHTML, ownerOptions } from './ui.js';
import { $, $$, esc, ICON_CAMERA, store, toast, view } from './util.js';

export async function renderBarcode(_m, params) {
  // ?book=ID means "this scan is for that specific record".
  const targetId = params && params.get('book');
  let target = null;
  if (targetId) {
    try { target = await api(`/api/books/${targetId}`); } catch { /* fall back to normal scanning */ }
  }
  view.innerHTML = `
    ${target ? `<a class="back" href="#/book/${target.id}">‹ Cancel</a>` : ''}
    <h1>${target ? 'Update from barcode' : 'Scan a barcode'}</h1>
    ${target ? `<div class="item" style="margin-bottom:12px">${coverHTML(target)}<div class="meta">
        <div class="title">${esc(target.title)}</div><div class="authors">${esc(target.authors)}</div>
        <div class="small muted">Scan the barcode of your copy to fill in its ISBN and edition details.</div></div></div>` : ''}
    <div id="camwrap" class="camwrap">
      <video id="cam" playsinline muted></video>
      <div class="reticle"></div>
      <p class="camhint" id="camHint">Point at the barcode on the back cover</p>
      <div class="camtools hidden" id="camTools">
        <button class="camtool hidden" id="torchBtn" type="button" aria-pressed="false" aria-label="Torch">Torch</button>
        <input class="hidden" id="zoomIn" type="range" aria-label="Zoom">
      </div>
    </div>
    <label class="check" style="margin-top:8px"><input type="checkbox" id="batchToggle"> Batch mode: keep scanning, review at the end</label>
    <div class="actions" style="margin:12px 0 0"><button class="btn" id="photoBtn" type="button">${ICON_CAMERA} Take a photo of the barcode</button>
      <input id="photoIn" type="file" accept="image/*" capture="environment" hidden></div>
    <form class="row" id="isbnForm" style="margin:12px 0">
      <input id="isbnIn" type="text" inputmode="numeric" placeholder="…or type the ISBN" autocomplete="off">
      <button class="btn" type="submit" style="flex:none">Look up</button>
    </form>
    <div id="scanResult"></div>
    <div id="batchQueue"></div>`;

  const result = $('#scanResult');
  const resume = () => { result.innerHTML = ''; $('#camwrap').classList.remove('hidden'); begin(); };

  const batch = createBatch($('#batchQueue'));
  let batchOn = false;

  async function handle(isbn) {
    if (batchOn) { batch.add(isbn); return; }   // the camera stays on; the code just joins the queue
    stopCamera();
    $('#camwrap').classList.add('hidden');
    result.innerHTML = '<div class="empty"><div class="spinner"></div><p>Looking it up…</p></div>';
    let data;
    try { data = await api(`/api/isbn/${encodeURIComponent(isbn)}`); } catch (e) {
      result.innerHTML = `<div class="warnbox">${esc(e.message)}</div>
        <div class="actions"><button class="btn primary" id="next">Scan next</button></div>`;
      $('#next').onclick = resume;
      return;
    }
    if (target) {
      // The user said which record this is, so offer exactly that one, whatever the title lookup returned.
      data.candidates = data.exact.some((b) => b.id === target.id) ? [] : [target];
      data.other_editions = [];
    }
    showScanResult(result, data, resume, target);
  }

  let hintTimer = null;

  /** Torch and zoom, only where this camera offers them (many Android phones; not iPhone Safari). */
  function showCameraTools() {
    if (!$('#camTools')) return;   // the user already left this page
    const c = cameraControls();
    $('#camTools').classList.toggle('hidden', !c.torch && !c.zoom);
    $('#torchBtn').classList.toggle('hidden', !c.torch);
    $('#torchBtn').setAttribute('aria-pressed', 'false');
    $('#torchBtn').onclick = async () => {
      const on = $('#torchBtn').getAttribute('aria-pressed') !== 'true';
      try { await setTorch(on); $('#torchBtn').setAttribute('aria-pressed', String(on)); } catch { /* not supported after all */ }
    };
    const z = $('#zoomIn');
    z.classList.toggle('hidden', !c.zoom);
    if (c.zoom) {
      Object.assign(z, { min: c.zoom.min, max: Math.min(c.zoom.max, c.zoom.min + 4), step: c.zoom.step, value: c.zoom.min });
      z.oninput = () => { setZoom(Number(z.value)).catch(() => {}); };
    }
  }

  async function begin() {
    onCameraResume(begin);   // come back on after the app was in the background
    try {
      await startScanner($('#cam'), handle, (text) => {
        // Something was seen, but it is not a book (books start 978 or 979).
        $('#camHint').textContent = `That barcode (${text.slice(0, 14)}) is not a book. Use the one starting 978 or 979.`;
        clearTimeout(hintTimer);
        hintTimer = setTimeout(() => { $('#camHint').textContent = 'Point at the barcode on the back cover'; }, 4000);
      }, { continuous: batchOn });
      showCameraTools();
    } catch (e) {
      $('#camwrap').classList.add('hidden');
      result.innerHTML = `<div class="warnbox">${esc(cameraMessage(e))}</div>`;
    }
  }

  $('#batchToggle').onchange = (e) => {
    batchOn = e.target.checked;
    result.innerHTML = '';
    stopCamera();
    $('#camwrap').classList.remove('hidden');
    begin();
  };
  $('#isbnForm').onsubmit = (e) => {
    e.preventDefault();
    const v = $('#isbnIn').value.trim();
    if (v) { $('#isbnIn').value = ''; $('#isbnIn').blur(); handle(v); }
  };
  $('#photoBtn').onclick = () => $('#photoIn').click();
  $('#photoIn').onchange = async (e) => {
    const file = e.target.files[0];
    e.target.value = '';
    if (!file) return;
    stopCamera();
    $('#camwrap').classList.add('hidden');
    result.innerHTML = '<div class="empty"><div class="spinner"></div><p>Reading the barcode…</p></div>';
    let isbn = '';
    try { isbn = await decodePhoto(file); } catch { /* fall through to the message */ }
    if (isbn) return handle(isbn);
    result.innerHTML = `<div class="warnbox">Couldn't read a barcode in that photo. Get closer, keep the barcode flat and sharp, or type the ISBN.</div>
      <div class="actions"><button class="btn primary" id="next">Try again</button></div>`;
    $('#next').onclick = resume;
  };
  begin();
}

function showScanResult(result, data, resume, target) {
  const b = data.book;
  const exact = data.exact;
  const candidates = data.candidates;
  const targetInExact = !!target && exact.some((e) => e.id === target.id);
  const bookCard = `<div class="item" style="margin-bottom:12px">${coverHTML({ cover: b.cover_url, title: b.title })}
      <div class="meta"><div class="title">${esc(b.title || 'Unknown title')}</div>
      <div class="authors">${esc(b.authors)}</div>
      <div class="small muted">${esc([b.publisher, b.published_year, b.isbn13].filter(Boolean).join(' · '))}</div></div></div>`;

  let html = exact.length ? '' : wishBanner(data.wishes, { upgrade: data.upgrade });
  if (data.series) {
    const sr = data.series;
    html += `<div class="warnbox" style="margin-bottom:10px">Part of <a href="#/series/${encodeURIComponent(sr.name)}">${esc(sr.name)}</a>: you own ${esc(sr.owned_text || 'none yet')}${sr.this ? `, this is #${esc(sr.this)}` : ''}${sr.total ? ` of ${sr.total}` : ''}.</div>`;
  }
  if (exact.length) {
    html += `<div class="verdict own"><span class="mark">✓</span><div>${targetInExact ? 'Already up to date' : 'You own this'}
        <div class="sub">${esc(exact.map((e) => (e.owner || 'In library') + (e.edition ? ` · ${e.edition}` : '')).join(', '))}</div></div></div>
      <div class="list" style="margin-bottom:12px">${exact.map(bookItem).join('')}</div>`;
    // Scanning from a record's page updates that record, even when another copy already has this ISBN.
    const refreshId = target && targetInExact ? target.id : exact[0].id;
    if (data.found && !(target && !targetInExact)) {
      html += `<button class="btn block" data-refresh="${refreshId}" style="margin-bottom:10px">Refresh its details from this scan</button>`;
    }
    // Another record of the same book (e.g. the other owner's copy) can take this ISBN too.
    if (candidates.length) {
      html += `<h2>${target ? 'The book you scanned for' : 'Another copy?'}</h2>` + candidates.map((c) => `<div class="card" style="margin-bottom:10px">
          <div class="list">${bookItem(c)}</div>
          <button class="btn primary block" data-apply="${c.id}" style="margin-top:10px">${target
            ? `Attach this ISBN to “${esc(c.title.length > 28 ? c.title.slice(0, 26) + '…' : c.title)}”`
            : `Also attach to ${c.owner ? `${esc(c.owner)}’s` : 'this'} copy`}</button>
        </div>`).join('');
    }
  } else if (candidates.length) {
    html += `<div class="verdict maybe"><span class="mark">?</span><div>${target ? 'Update this record?' : 'Is this one of yours?'}
        <div class="sub">${target ? 'This attaches the scanned ISBN and edition details' : 'Matches a book in your library that has no ISBN yet'}</div></div></div>
      ${data.found ? bookCard : ''}
      ${candidates.map((c) => `<div class="card" style="margin-bottom:10px">
          <div class="list">${bookItem(c)}</div>
          <button class="btn primary block" data-apply="${c.id}" style="margin-top:10px">Yes, update “${esc(c.title.length > 28 ? c.title.slice(0, 26) + '…' : c.title)}”</button>
        </div>`).join('')}`;
  } else {
    html += `<div class="verdict none"><span class="mark">✗</span><div>Not in your library
        <div class="sub">${data.found ? 'Add it if you buy it' : `No online match for ${esc(b.isbn13)}`}</div></div></div>`;
    if (data.found) html += bookCard;
    if (b.title) html += `<button class="btn block" style="margin-bottom:10px" data-wish-add="${esc(b.title)}">Add to wishlist instead</button>`;
  }
  if (data.other_editions.length) {
    html += `<div class="warnbox" style="margin-bottom:10px">You own a different edition:
      ${data.other_editions.map((o) => `<a href="#/book/${o.id}">${esc(o.title)}</a>${o.edition ? ` (${esc(o.edition)})` : ''}`).join(', ')}</div>`;
  }

  // Adding a brand-new record is the fallback, tucked away when a match was offered.
  if (!exact.length) {
    const form = data.found
      ? `<div class="card form" style="margin-bottom:12px">
          <div class="field"><label for="s_owner">Owner</label><select id="s_owner">${ownerOptions(store('lastOwner') || '')}</select></div>
          <div class="field"><label for="s_edition">Special edition details</label>
            <input type="text" id="s_edition" placeholder="e.g. signed, Folio Society, sprayed edges"></div>
          <div class="field" style="margin:0"><label for="s_tags">Tags</label>
            <input type="text" id="s_tags" value="${esc(((b.categories || [])[0] || '').toLowerCase())}" placeholder="fantasy, gift"></div>
        </div>
        <button class="btn ${candidates.length ? '' : 'primary'} block big" id="addScanned">Add as a new book</button>`
      : `<button class="btn primary block" id="manual">Enter details by hand</button>`;
    html += candidates.length && !target
      ? `<details style="margin-top:6px"><summary class="small muted" style="cursor:pointer;padding:6px 0">None of these: it's a different book</summary>${form}</details>`
      : (candidates.length ? '' : form);
  }
  html += `<button class="btn block" id="next" style="margin-top:10px">Scan next</button>`;
  result.innerHTML = html;
  $('#next').onclick = resume;

  const done = (updated) => {
    toast(`Updated “${updated.title}”`);
    if (target) location.hash = `#/book/${updated.id}`;   // came from a record: go back to it
    else resume();                                         // batch mode: keep scanning
  };

  /** Show old -> new for each field the scan would change, and let the user untick any to keep. */
  const review = async (id, btn) => {
    btn.disabled = true;
    let pre;
    try { pre = await api(`/api/books/${id}/apply-isbn/preview`, { json: { isbn: b.isbn13 } }); } catch (e) {
      toast(e.message, true);
      btn.disabled = false;
      return;
    }
    if (!pre.changes.length) {
      toast('Already up to date');
      if (target) location.hash = `#/book/${id}`; else resume();
      return;
    }
    const short = (v) => { const t = String(v ?? ''); return t.length > 80 ? `${t.slice(0, 78)}…` : t; };
    result.innerHTML = `<div class="verdict maybe"><span class="mark">?</span><div>Review the changes
        <div class="sub">Untick anything you want to keep as it is</div></div></div>
      <div class="card">${pre.changes.map((c) => `<label class="chg">
          <input type="checkbox" checked data-field="${esc(c.field)}">
          <span><strong>${esc(c.label)}</strong><br>
            <span class="muted">${c.old === '' || c.old == null ? '(empty)' : esc(short(c.old))}</span> →
            <span>${esc(short(c.new))}</span></span></label>`).join('')}</div>
      <button class="btn primary block big" id="applyChecked">Apply selected</button>
      <button class="btn block" id="cancelReview" style="margin-top:10px">Cancel</button>`;
    $('#cancelReview').onclick = () => showScanResult(result, data, resume, target);
    $('#applyChecked').onclick = async () => {
      const fields = $$('input[data-field]:checked', result).map((el) => el.dataset.field);
      $('#applyChecked').disabled = true;
      try {
        done(await api(`/api/books/${id}/apply-isbn`, { json: { isbn: b.isbn13, fields } }));
      } catch (e) { toast(e.message, true); $('#applyChecked').disabled = false; }
    };
  };
  wireWishButtons(result, resume, { authors: b.authors, isbn13: b.isbn13, cover_url: b.cover_url });
  $$('[data-apply]', result).forEach((btn) => { btn.onclick = () => review(btn.dataset.apply, btn); });
  $$('[data-refresh]', result).forEach((btn) => { btn.onclick = () => review(btn.dataset.refresh, btn); });

  if ($('#manual', result)) $('#manual').onclick = () => { state.draft = { isbn13: b.isbn13, isbn10: b.isbn10 }; location.hash = '#/add'; };
  if ($('#addScanned', result)) $('#addScanned').onclick = async () => {
    const btn = $('#addScanned');
    btn.disabled = true;
    const owner = $('#s_owner').value;
    if (owner) store('lastOwner', owner);
    const { categories, source, ...book } = b;
    try {
      const saved = await api('/api/books', { json: {
        ...book, owner, edition: $('#s_edition').value.trim(),
        tags: $('#s_tags').value.split(',').map((t) => t.trim()).filter(Boolean),
      } });
      toast(`Added “${saved.title}”`);
      resume();
    } catch (e) { toast(e.message, true); btn.disabled = false; }
  };
}
