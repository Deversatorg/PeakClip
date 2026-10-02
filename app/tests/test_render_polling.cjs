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
