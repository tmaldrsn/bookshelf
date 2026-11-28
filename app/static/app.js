/* Bookshelf front end: vanilla JS, hash routing, no build step. Native ES modules from ./js/. */
import { loadConfig } from './js/state.js';
import { route } from './js/router.js';

// ---------- boot ----------

(async () => {
  await loadConfig();
  route();
  if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost')) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
})();
