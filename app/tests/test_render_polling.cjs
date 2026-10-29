const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { test } = require('node:test');

const moduleUrl = pathToFileURL(path.resolve(__dirname, '../../frontend/src/renderPolling.js'));
const response = (state) => ({ ok: true, json: async () => state });
const noWait = async () => {};

test('queued render reports waiting once, then running, then returns the clip', async () => {
  const { waitForRender } = await import(moduleUrl.href);
  const states = [
    { status: 'queued', position: 2 },
    { status: 'queued', position: 1 },
    { status: 'running' },
    { status: 'done', results: [{ ok: true, version_id: 7 }] },
  ];
  const seen = [];
  const urls = [];
  const result = await waitForRender('render id', (state) => seen.push(state),
    async (url) => { urls.push(url); return response(states.shift()); }, noWait);
  assert.deepEqual(seen, ['queued', 'running', 'done']);
  assert.deepEqual(urls, Array(4).fill('/api/renders/render%20id'));
  assert.equal(result.version_id, 7);
});

test('transient network failure does not hide a render failure', async () => {
  const { waitForRender } = await import(moduleUrl.href);
  let calls = 0;
  const fetcher = async () => {
    if (++calls === 1) throw new Error('brief disconnect');
    return response({ status: 'error', error: 'Перерисовка не завершилась' });
  };
  await assert.rejects(waitForRender('id', () => {}, fetcher, noWait),
    /Перерисовка не завершилась/);
  assert.equal(calls, 2);
});

test('temporary queue outage keeps polling the accepted render', async () => {
  const { waitForRender } = await import(moduleUrl.href);
  const states = [
    { ok: false, status: 503, json: async () => ({ detail: 'render_queue_unavailable' }) },
    response({ status: 'done', results: [{ ok: true, version_id: 8 }] }),
  ];
  const delays = [];
  const result = await waitForRender('accepted', () => {}, async () => states.shift(),
    async (ms) => { delays.push(ms); });
  assert.equal(result.version_id, 8);
  assert.ok(delays.some((ms) => ms >= 30000), 'Retry-After should slow outage polling');
});

test('prolonged queue outage eventually gives a retryable error', async () => {
  const { waitForRender } = await import(moduleUrl.href);
  let calls = 0;
  await assert.rejects(waitForRender('accepted', () => {}, async () => {
    calls += 1;
    return { ok: false, status: 503, json: async () => ({ detail: 'render_queue_unavailable' }) };
  }, noWait), (err) => err.status === 503 && err.errorType === 'busy');
  assert.equal(calls, 5);
});

test('accepted render missing after Redis data loss explains lost result', async () => {
  const { waitForRender } = await import(moduleUrl.href);
  await assert.rejects(waitForRender('accepted', () => {}, async () => ({
    ok: false, status: 404, json: async () => ({ detail: 'Перерисовка не найдена' }),
  }), noWait), (err) => err.status === 404 &&
    err.message === 'render_result_unavailable' && err.errorType === 'busy');
});

test('expired session during render polling preserves the 401 for UI sign-in handling', async () => {
  const { waitForRender } = await import(moduleUrl.href);
  await assert.rejects(waitForRender('accepted', () => {}, async () => ({
    ok: false, status: 401, json: async () => ({ detail: 'Нужно войти' }),
  }), noWait), (err) => err.status === 401 && err.message === 'Нужно войти');
});
