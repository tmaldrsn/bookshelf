/* Bookshelf front end: vanilla JS, hash routing, no build step. Native ES modules from ./js/. */
import { loadConfig } from './js/state.js';
import { route } from './js/router.js';
import { startSnapshotRefresh } from './js/offline.js';
import { registerServiceWorker } from './js/swupdate.js';

// ---------- boot ----------

(async () => {
  await loadConfig();
  route();
  registerServiceWorker();
  startSnapshotRefresh();
})();
