/* Fetch wrapper for the JSON API. */

/** Like api(), but resolves to {data, res} so callers can read response headers. */
export async function apiFull(path, opts = {}) {
  const init = { ...opts };
  if (opts.json !== undefined) {
    init.method = init.method || 'POST';
    init.headers = { 'Content-Type': 'application/json' };
    init.body = JSON.stringify(opts.json);
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch {
    throw new Error(navigator.onLine === false
      ? "You're offline. Reconnect and try again."
      : "Can't reach the library server. Check your connection and try again.");
  }
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) {
    const detail = data && data.detail;
    throw new Error(typeof detail === 'string' ? detail : `Request failed (${res.status})`);
  }
  return { data, res };
}

export async function api(path, opts = {}) {
  return (await apiFull(path, opts)).data;
}

/** One page of a list endpoint plus the real total from X-Total-Count. */
export async function apiList(path) {
  const { data, res } = await apiFull(path);
  const total = parseInt(res.headers.get('X-Total-Count'), 10);
  return { items: data, total: Number.isNaN(total) ? data.length : total };
}
