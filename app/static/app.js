/* Bookshelf front end: vanilla JS, hash routing, no build step. Native ES modules from ./js/. */
import { loadConfig } from './js/state.js';
import { route } from './js/router.js';
import { startSnapshotRefresh } from './js/offline.js';
import { registerServiceWorker } from './js/swupdate.js';

// ---------- boot ----------

// "/" jumps to the search box, as on most sites (not while typing in a field).
document.addEventListener('keydown', (e) => {
  if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target;
  if (t && (t.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName))) return;
  e.preventDefault();
  if (location.hash && location.hash !== '#/') location.hash = '#/';
  setTimeout(() => document.getElementById('q')?.focus(), 0);
});

(async () => {
  await loadConfig();
  route();
  registerServiceWorker();
  startSnapshotRefresh();
})();
