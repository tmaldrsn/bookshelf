/** Register the service worker and offer "New version, refresh" when an updated one is waiting. */
import { $ } from './util.js';

export function registerServiceWorker() {
  if (!('serviceWorker' in navigator) || !(location.protocol === 'https:' || location.hostname === 'localhost')) return;
  navigator.serviceWorker.register('/sw.js').then((reg) => {
    const offer = (worker) => {
      const bar = $('#update');
      if (!bar || !worker) return;
      bar.classList.remove('hidden');
      bar.onclick = () => worker.postMessage('SKIP_WAITING');
    };
    // Only when a worker was already running: the very first install is not an "update".
    if (reg.waiting && navigator.serviceWorker.controller) offer(reg.waiting);
    reg.addEventListener('updatefound', () => {
      const w = reg.installing;
      w?.addEventListener('statechange', () => {
        if (w.state === 'installed' && navigator.serviceWorker.controller) offer(w);
      });
    });
  }).catch(() => {});
  let reloading = false;
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    if (reloading) return;
    reloading = true;
    location.reload();
  });
}
