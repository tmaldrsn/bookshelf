/* Markup helpers shared by several views. */
import { CONFIG } from './state.js';
import { esc } from './util.js';

// A cover that fails to load turns into the title placeholder. One listener for every image (no inline handlers,
// so the Content-Security-Policy can forbid inline script). Errors do not bubble, hence the capture phase.
document.addEventListener('error', (e) => {
  const img = e.target;
  if (!img || img.tagName !== 'IMG' || img.dataset.title === undefined) return;
  const div = document.createElement('div');
  div.className = `${[...img.classList].join(' ')} placeholder`;
  div.textContent = img.dataset.title;
  img.replaceWith(div);
}, true);

export function coverHTML(b, cls = 'cover') {
  const src = b.cover || b.cover_url;
  if (src) return `<img class="${cls}" src="${esc(src)}" alt="" loading="lazy" data-title="${esc(b.title || '')}">`;
  return `<div class="${cls} placeholder">${esc(b.title)}</div>`;
}

/** A steady hue per owner name, so each person's books look alike everywhere. */
export function ownerHue(name) {
  let h = 0;
  for (const c of String(name)) h = (h * 31 + c.charCodeAt(0)) % 360;
  return h;
}

export function chips(b) {
  const out = [];
  if (b.read_at) out.push(`<span class="chip good">✓ Read ${esc(b.read_at)}</span>`);
  if (b.owner) out.push(`<span class="chip owner" style="--oh:${ownerHue(b.owner)}">${esc(b.owner)}</span>`);
  if (b.format) out.push(`<span class="chip">${esc(b.format)}</span>`);
  if (b.edition) out.push(`<span class="chip edition">${esc(b.edition.length > 40 ? b.edition.slice(0, 38) + '…' : b.edition)}</span>`);
  if (b.signed) out.push('<span class="chip edition">Signed</span>');
  if (b.first_printing) out.push('<span class="chip edition">First printing</span>');
  if (b.copies > 1) out.push(`<span class="chip">${b.copies} copies</span>`);
  return out.join('');
}

export function bookItem(b) {
  return `<a class="item" href="#/book/${b.id}">
    ${coverHTML(b)}
    <div class="meta">
      <div class="title">${esc(b.title)}${b.subtitle ? `<span class="muted" style="font-weight:500">: ${esc(b.subtitle)}</span>` : ''}</div>
      <div class="authors">${esc(b.authors)}</div>
      <div class="chips">${chips(b)}</div>
    </div>
  </a>`;
}

export function ownerOptions(selected) {
  const owners = [...new Set([...CONFIG.owners, ...(selected ? [selected] : [])])];
  return `<option value="">—</option>` + owners.map((o) =>
    `<option ${o === selected ? 'selected' : ''}>${esc(o)}</option>`).join('');
}

export function datalist(id, values) {
  return `<datalist id="${id}">${values.map((v) => `<option value="${esc(v)}">`).join('')}</datalist>`;
}

/** One look for "that didn't load": the message and a Retry button (wired by the caller via #retry). */
export function errorHTML(err, retry = true) {
  return `<div class="empty"><div class="verdict none" style="text-align:left"><span class="mark">!</span><div>Couldn't load this
      <div class="sub">${esc(err.message || err)}</div></div></div>${retry ? '<p><button class="btn" id="retry">Try again</button></p>' : ''}</div>`;
}
