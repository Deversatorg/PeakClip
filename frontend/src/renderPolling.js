// RQ keeps a render queued while the single pilot GPU worker finishes another
// job. Report the transition so the UI does not claim encoding has started.
export async function waitForRender(renderId, onStatus = () => {},
  fetcher = fetch, delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms))) {
  const failure = (message, status, errorType, renderTerminal = false) =>
    Object.assign(new Error(message), { status, errorType, renderTerminal });
  let misses = 0;
  let lastStatus = '';
  for (;;) {
    await delay(1000);
    let res;
    try {
      res = await fetcher('/api/renders/' + encodeURIComponent(renderId));
    } catch (err) {
      if (++misses >= 5) throw err;
      continue;
    }
    const state = await res.json().catch(() => ({}));
    if (res.status === 503 && state.detail === 'render_queue_unavailable') {
      if (lastStatus !== 'unavailable') {
        lastStatus = 'unavailable';
        onStatus('unavailable');
      }
      if (++misses >= 5) throw failure('render_queue_unavailable', 503, 'busy');
      await delay(30000);
      continue;
    }
    misses = 0;
    if (res.status === 404) throw failure('render_result_unavailable', 404, 'busy');
    if (!res.ok) throw failure(state.detail ? String(state.detail) : `HTTP ${res.status}`, res.status, state.error_type);
    if (state.status !== lastStatus) {
      lastStatus = state.status;
      onStatus(state.status);
    }
    if (state.status === 'done') {
      const item = (state.results || [])[0];
      if (!item) throw failure('render_empty', 500);
      if (!item.ok) {
        const errType = item.error_type || state.error_type || (item.status === 400 ? 'refusal' : 'error');
        throw failure(item.refusal || item.error || 'render_failed',
          item.status || state.http_status || 500, errType, true);
      }
      return item;
    }
    if (state.status === 'error') {
      throw failure(state.error || 'render_failed', 500, 'error', state.retryable !== true);
    }
  }
}
