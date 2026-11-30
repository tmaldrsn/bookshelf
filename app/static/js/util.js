/* DOM and formatting helpers shared by every module. */

export const $ = (sel, el = document) => el.querySelector(sel);
export const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
export const view = $('#view');

export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/** Light, Dark or System (the default). Applied through data-theme on <html>; index.html sets it before first paint. */
export function applyTheme(mode) {
  if (mode === 'light' || mode === 'dark') document.documentElement.dataset.theme = mode;
  else delete document.documentElement.dataset.theme;
}

export function store(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    localStorage.setItem(key, value);
  } catch { /* private mode etc. */ }
  return null;
}

let toastTimer;
export function toast(msg, error = false) {
  const t = $('#toast');
  t.textContent = msg;
  t.className = `toast show${error ? ' error' : ''}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.className = 'toast'; }, error ? 5000 : 2600);
}

/** Today's date in the user's local timezone, as YYYY-MM-DD. */
export function todayISO() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export function debounce(fn, ms) {
  let t;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}

/** Downscale a phone photo before upload (used for custom cover photos). */
export async function shrink(file, max = 2576) {
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' });
    const scale = Math.min(1, max / Math.max(bmp.width, bmp.height));
    if (scale === 1 && file.size < 3_500_000 && file.type === 'image/jpeg') return file;
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(bmp.width * scale);
    canvas.height = Math.round(bmp.height * scale);
    canvas.getContext('2d').drawImage(bmp, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((r) => canvas.toBlob(r, 'image/jpeg', 0.88));
    return blob || file;
  } catch {
    return file; // let the server deal with it
  }
}

export const ICON_BARCODE = '<svg viewBox="0 0 24 24"><path d="M4 8V6a2 2 0 0 1 2-2h2M16 4h2a2 2 0 0 1 2 2v2M20 16v2a2 2 0 0 1-2 2h-2M8 20H6a2 2 0 0 1-2-2v-2"/><path d="M8 9v6M12 9v6M16 9v6"/></svg>';
export const ICON_CAMERA = '<svg viewBox="0 0 24 24"><path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/></svg>';

export function filePicker(onFile, { capture = true } = {}) {
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = 'image/*';
  if (capture) input.capture = 'environment';
  input.onchange = () => { if (input.files[0]) onFile(input.files[0]); };
  input.click();
}

/** A UTC timestamp from the server ("2026-01-15 23:30:00") as a local YYYY-MM-DD date. */
export function localDate(utc) {
  if (!utc) return '';
  const d = new Date(`${utc.replace(' ', 'T')}${/[zZ]|[+-]\d\d:?\d\d$/.test(utc) ? '' : 'Z'}`);
  if (Number.isNaN(d.getTime())) return utc.slice(0, 10);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/** Checksum check for an ISBN-10 or ISBN-13 as the user types (hyphens and spaces allowed). */
export function isbnProblem(raw, kind) {
  const v = String(raw || '').replace(/[\s-]/g, '').toUpperCase();
  if (!v) return '';
  const want = kind === 13 ? 13 : 10;
  if (!(want === 13 ? /^\d{13}$/ : /^\d{9}[\dX]$/).test(v)) return `An ISBN-${want} has ${want} ${want === 13 ? 'digits' : 'characters'}.`;
  let sum = 0;
  if (want === 13) {
    for (let i = 0; i < 12; i++) sum += (i % 2 ? 3 : 1) * Number(v[i]);
    return (10 - (sum % 10)) % 10 === Number(v[12]) ? '' : 'The check digit is wrong. Check the digits.';
  }
  for (let i = 0; i < 9; i++) sum += (10 - i) * Number(v[i]);
  sum += v[9] === 'X' ? 10 : Number(v[9]);
  return sum % 11 === 0 ? '' : 'The check digit is wrong. Check the digits.';
}
