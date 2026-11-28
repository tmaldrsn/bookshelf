/* Hash router. */
import { renderSearch } from './search.js';
import { renderLibrary } from './library.js';
import { renderBook } from './book.js';
import { renderAdd, renderEdit } from './form.js';
import { renderBarcode } from './scan.js';
import { stopCamera } from './scanner.js';
import { state } from './state.js';
import { $$ } from './util.js';

const routes = [
  [/^#\/?$/, renderSearch, 'search'],
  [/^#\/library$/, renderLibrary, 'library'],
  [/^#\/scan$/, renderBarcode, 'scan'],
  [/^#\/add$/, renderAdd, 'add'],
  [/^#\/book\/(\d+)\/edit$/, renderEdit, 'library'],
  [/^#\/book\/(\d+)$/, renderBook, 'library'],
];

export function route() {
  stopCamera();
  const [path, query] = (location.hash || '#/').split('?');
  const params = new URLSearchParams(query || '');
  for (const [re, fn, tab] of routes) {
    const m = path.match(re);
    if (m) {
      $$('.tabbar a').forEach((a) => a.classList.toggle('active', a.dataset.tab === tab));
      window.scrollTo(0, 0);
      fn(m, params);
      return;
    }
  }
  location.hash = '#/';
}

window.addEventListener('hashchange', () => { state.nav++; route(); });
