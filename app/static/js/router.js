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

// Back should land where you were: the Library remembers its scroll position and how many books were loaded.
history.scrollRestoration = 'manual';
let viaPop = false;       // true when this navigation is Back/Forward rather than a tapped link
let prevRoute = null;
let libraryScroll = null;
window.addEventListener('popstate', () => { viaPop = true; });

export function route() {
  stopCamera();
  if (prevRoute === 'library-list') libraryScroll = { y: window.scrollY, loaded: state.libLoaded || 0 };
  const [path, query] = (location.hash || '#/').split('?');
  const params = new URLSearchParams(query || '');
  for (const [re, fn, tab] of routes) {
    const m = path.match(re);
    if (m) {
      $$('.tabbar a').forEach((a) => {
        const on = a.dataset.tab === tab;
        a.classList.toggle('active', on);
        if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
      });
      const isList = fn === renderLibrary;
      const fromList = prevRoute === 'library-list';
      state.restore = isList && viaPop && libraryScroll ? libraryScroll : null;
      viaPop = false;
      prevRoute = isList ? 'library-list' : tab;
      window.scrollTo(0, 0);
      const go = () => fn(m, params);
      // Between the Library and a book the cover grows into place (skipped when motion is reduced).
      const motion = !matchMedia('(prefers-reduced-motion: reduce)').matches && document.startViewTransition;
      if (motion && !isList && tab === 'library' && fromList) {
        document.startViewTransition(async () => { await go(); });
      } else go();
      return;
    }
  }
  location.hash = '#/';
}

window.addEventListener('hashchange', () => { state.nav++; route(); });
