import test from 'node:test';
import assert from 'node:assert/strict';
import { waitForRenderAttempt } from '../src/jobRequests.js';

test('failed queued render keeps its key for a deliberate retry', async () => {
  const values = new Map();
  const previousStorage = globalThis.sessionStorage;
  globalThis.sessionStorage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key),
  };
  const storageKey = 'peakclip:render-attempt:title:test';
  values.set(storageKey, JSON.stringify([{ key: 'same-render-key' }]));
  const response = { renderAttempt: { storageKey, key: 'same-render-key' } };
  const poll = async (_url) => ({
    ok: true,
    status: 200,
    json: async () => ({ status: 'error', error: 'Retry render', retryable: true }),
  });
  const terminalPoll = async (_url) => ({
    ok: true,
    status: 200,
    json: async () => ({ status: 'error', error: 'Render failed', retryable: false }),
  });

  try {
    await assert.rejects(waitForRenderAttempt(response, 'render-id', () => {},
      poll, async () => {}), (error) => error.renderTerminal === false);
    assert.equal(JSON.parse(values.get(storageKey))[0].key, 'same-render-key');

    await assert.rejects(waitForRenderAttempt(response, 'render-id', () => {},
      terminalPoll, async () => {}), (error) => error.renderTerminal === true);
    assert.equal(values.has(storageKey), false);
  } finally {
    globalThis.sessionStorage = previousStorage;
  }
});
