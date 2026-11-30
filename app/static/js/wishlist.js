/* Wishlist (B29): books someone wants. A wish is never counted as owned. */
import { api } from './api.js';
import { CONFIG, loadConfig } from './state.js';
import { coverHTML, errorHTML, ownerOptions } from './ui.js';
import { $, $$, esc, toast, view } from './util.js';

const wantsText = (w) => `${w.wanted_by ? esc(w.wanted_by) : 'Someone'} wants ${w.format ? `the ${esc(w.format.toLowerCase())}` : 'this'}`;

/** The "On your wishlist" notice for search and scan results, with a one-tap "Bought it". */
export function wishBanner(wishes, { owned = false, upgrade = false } = {}) {
  if (!wishes || !wishes.length) return '';
  const heading = upgrade ? 'Upgrade found' : 'On your wishlist';
  return `<div class="verdict maybe"><span class="mark">★</span><div>${heading}
      <div class="sub">${wishes.map((w) => `${wantsText(w)}${owned || upgrade ? ' (you already own an edition)' : ''}`).join(' · ')}</div></div></div>
    ${wishes.map((w) => `<button class="btn primary block" style="margin-bottom:10px" data-wish-buy="${w.id}">Bought it: move “${esc(w.title.length > 26 ? `${w.title.slice(0, 24)}…` : w.title)}” to the library</button>`).join('')}`;
}

/** Wire "Add to wishlist" and "Bought it" buttons inside a result area. onChange runs after either succeeds. */
export function wireWishButtons(root, onChange, extra = {}) {
  $$('[data-wish-add]', root).forEach((btn) => {
    btn.onclick = async () => {
      btn.disabled = true;
      try {
        await api('/api/wishes', { json: { title: btn.dataset.wishAdd, ...extra } });
        CONFIG.wishes += 1;
        toast('Added to your wishlist');
        onChange();
      } catch (e) { toast(e.message, true); btn.disabled = false; }
    };
  });
  $$('[data-wish-buy]', root).forEach((btn) => {
    btn.onclick = async () => {
      btn.disabled = true;
      try {
        const book = await api(`/api/wishes/${btn.dataset.wishBuy}/buy`, { json: {} });
        toast(`Moved “${book.title}” to your library`);
        location.hash = `#/book/${book.id}`;
      } catch (e) { toast(e.message, true); btn.disabled = false; }
    };
  });
}

export async function renderWishlist() {
  await loadConfig();
  view.innerHTML = '<div class="empty"><div class="spinner"></div></div>';
  let wishes;
  try { wishes = await api('/api/wishes'); } catch (e) {
    view.innerHTML = `<a class="back" href="#/library">‹ Library</a>${errorHTML(e)}`;
    $('#retry').onclick = renderWishlist;
    return;
  }
  CONFIG.wishes = wishes.length;
  view.innerHTML = `
    <a class="back" href="#/library">‹ Library</a>
    <div class="topbar"><h1>Wishlist</h1>
      <button class="btn" id="shareWishes" ${wishes.length ? '' : 'disabled'}>Share as text</button></div>
    <p class="small muted">Wishes are not part of your library: they don't show up in search verdicts, stats or exports.</p>
    <div class="list">${wishes.map((w) => `<div class="card" style="margin-bottom:10px">
        <div class="item" style="padding:0">${coverHTML({ cover: w.cover_url, title: w.title })}
          <div class="meta"><div class="title">${esc(w.title)}</div><div class="authors">${esc(w.authors)}</div>
            <div class="chips">${w.wanted_by ? `<span class="chip owner">${esc(w.wanted_by)}</span>` : ''}${w.format ? `<span class="chip">${esc(w.format)}</span>` : ''}</div></div></div>
        <div class="actions"><button class="btn primary" data-wish-buy="${w.id}">Bought it</button>
          <button class="btn" data-wish-del="${w.id}">Remove</button></div></div>`).join('')
    || '<p class="muted">Nothing on the wishlist yet. Search or scan a book you don\'t own and tap Add to wishlist.</p>'}</div>
    <button class="btn block" id="checkReleases" style="margin-top:10px">Look for new books by authors you own</button>
    <h2>Add a wish</h2>
    <form class="form card" id="wishForm">
      <div class="field"><label for="w_title">Title *</label><input type="text" id="w_title" required></div>
      <div class="field"><label for="w_authors">Author</label><input type="text" id="w_authors"></div>
      <div class="grid2">
        <div class="field"><label for="w_format">Format wanted</label><select id="w_format"><option value="">Any</option>
          ${CONFIG.formats.map((f) => `<option>${esc(f)}</option>`).join('')}</select></div>
        <div class="field"><label for="w_by">Who wants it</label><select id="w_by">${ownerOptions('')}</select></div>
      </div>
      <button class="btn primary block" type="submit">Add to wishlist</button>
    </form>`;

  wireWishButtons(view, renderWishlist);
  $$('[data-wish-del]').forEach((btn) => {
    btn.onclick = async () => {
      try { await api(`/api/wishes/${btn.dataset.wishDel}`, { method: 'DELETE' }); renderWishlist(); } catch (e) { toast(e.message, true); }
    };
  });
  $('#wishForm').onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api('/api/wishes', { json: { title: $('#w_title').value, authors: $('#w_authors').value, format: $('#w_format').value,
        wanted_by: $('#w_by').value } });
      renderWishlist();
    } catch (err) { toast(err.message, true); }
  };
  $('#checkReleases').onclick = async () => {
    $('#checkReleases').disabled = true;
    try {
      const { found } = await api('/api/releases/check', { method: 'POST' });
      toast(found ? `${found} new suggestion${found === 1 ? '' : 's'} on the home screen` : 'Nothing new right now');
    } catch (e) { toast(e.message, true); }
    $('#checkReleases').disabled = false;
  };
  $('#shareWishes').onclick = async () => {
    const text = await (await fetch('/api/wishes/share.txt')).text();
    try {
      await navigator.clipboard.writeText(text);
      toast('Copied. Paste it into a message.');
    } catch {
      // Clipboard access can be refused (older Safari, plain http): show the text to copy by hand instead.
      $('#shareWishes').insertAdjacentHTML('afterend', `<textarea readonly id="shareText" rows="${text.split('\n').length + 1}">${esc(text)}</textarea>`);
      $('#shareText').select();
    }
  };
}
