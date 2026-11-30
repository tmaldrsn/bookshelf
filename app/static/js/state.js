/* Shared app state and the server config (owners, formats, tags). */
import { api, freshness } from './api.js';

export const CONFIG = { owners: [], formats: [], conditions: [], backup: null, releases: 0, lent: 0, wishes: 0, goal: 0, read_this_year: 0, year: 0, tags: [], locations: [], count: 0 };
export const state = {
  q: '',                                   // last search query
  lib: {},                                 // Library filters, see DEFAULTS in library.js
  restore: null,                           // scroll to restore when Back returns to the Library
  libLoaded: 0,
  draft: null,                             // prefilled book for the Add form
  nav: 0,                                  // hash changes since load, so Back knows if it can go back
  scan: null,                              // last scan results, so going back keeps them
};

let configAt = 0;
const CONFIG_TTL = 60_000;

/** Fetch the config unless it was loaded a moment ago and nothing has been written since. */
export async function loadConfig() {
  if (!freshness.configStale && Date.now() - configAt < CONFIG_TTL) return;
  try {
    Object.assign(CONFIG, await api('/api/config'));
    freshness.configStale = false;
    configAt = Date.now();
  } catch { /* keep defaults */ }
}
