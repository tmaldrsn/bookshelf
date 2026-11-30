/* Hash router. */
import { renderSearch } from './search.js';
import { renderLibrary } from './library.js';
import { renderBook } from './book.js';
import { renderAdd, renderEdit } from './form.js';
import { renderBarcode } from './scan.js';
import { renderStats, renderYear } from './stats.js';
import { renderSeries } from './series.js';
import { renderWishlist } from './wishlist.js';
import { stopCamera } from './scanner.js';
import { state } from './state.js';
import { $, $$ } from './util.js';

const routes = [
  [/^#\/?$/, renderSearch, 'search'],
  [/^#\/library$/, renderLibrary, 'library'],
  [/^#\/scan$/, renderBarcode, 'scan'],
  [/^#\/add$/, renderAdd, 'add'],
  [/^#\/stats$/, renderStats, 'library'],
  [/^#\/wishlist$/, renderWishlist, 'library'],
  [/^#\/series\/(.+)$/, renderSeries, 'library'],
  [/^#\/year\/(\d{4})$/, renderYear, 'library'],
  [/^#\/book\/(\d+)\/edit$/, renderEdit, 'library'],
  [/^#\/book\/(\d+)$/, renderBook, 'library'],
];

// Back should land where you were: the Library remembers its scroll position and how many books were loaded.
history.scrollRestoration = 'manual';
let viaPop = false;       // true when this navigation is Back/Forward rather than a tapped link
let prevRoute = null;
let libraryScroll = null;
window.addEventListener('popstate', () => { viaPop = true; });

// On a wide screen the list and the selected book sit side by side (B27): #view keeps the list, #detail the book.
const wideQuery = matchMedia('(min-width: 900px)');
const detail = $('#detail');
let listShown = null;     // 'library' | 'search' | null: which list #view currently holds

function markSelected() {
  const id = (location.hash.match(/^#\/book\/(\d+)/) || [])[1];
  document.querySelectorAll('#view a.item, #view .grid a, #view .shelf a').forEach((a) => {
    a.classList.toggle('sel', !!id && a.getAttribute('href') === `#/book/${id}`);
  });
}
new MutationObserver(() => { if (document.body.classList.contains('twopane')) markSelected(); })
  .observe($('#view'), { childList: true, subtree: true });
wideQuery.addEventListener('change', () => route());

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
      const isBook = fn === renderBook;
      document.body.classList.toggle('twopane', isBook && wideQuery.matches);
      if (isBook && wideQuery.matches) {
        // Keep the list (and its scroll position) where it is; only the book on the right changes.
        detail.classList.remove('hidden');
        if (!listShown) {
          listShown = 'library';
          renderLibrary(null, new URLSearchParams());
        }
        fn(m, params, detail);
        markSelected();
        return;
      }
      detail.classList.add('hidden');
      detail.innerHTML = '';
      listShown = isList ? 'library' : fn === renderSearch ? 'search' : null;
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
