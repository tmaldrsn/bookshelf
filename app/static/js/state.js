/* Shared app state and the server config (owners, formats, tags). */
import { api } from './api.js';

export const CONFIG = { owners: [], formats: [], tags: [], locations: [], count: 0 };
export const state = {
  q: '',                                   // last search query
  lib: { owner: '', tag: '', sort: 'recent', missing: false, read: '' },
  draft: null,                             // prefilled book for the Add form
  nav: 0,                                  // hash changes since load, so Back knows if it can go back
  scan: null,                              // last scan results, so going back keeps them
};

export async function loadConfig() {
  try { Object.assign(CONFIG, await api('/api/config')); } catch { /* keep defaults */ }
}
