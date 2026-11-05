const { test } = require('node:test');
const assert = require('node:assert/strict');
const { closeBrowserSite, stopChild } = require('./harness.cjs');

test('a stuck browser close fails within a deadline and still closes Vite', { timeout: 1000 }, async () => {
  let siteClosed = false;
  const browser = { close: () => new Promise(() => {}) };
  const site = { close: async () => { siteClosed = true; } };
  await assert.rejects(
    closeBrowserSite(browser, site, { browserTimeoutMs: 50 }),
    /Browser close timed out/,
  );
  assert.equal(siteClosed, true);
});

test('a stuck Vite close fails within a deadline', { timeout: 1000 }, async () => {
  await assert.rejects(
    closeBrowserSite(null, { close: () => new Promise(() => {}) }, { siteTimeoutMs: 50 }),
    /Vite close timed out/,
  );
});

test('a stuck spawned child fails within a deadline after its own kill request', { timeout: 1000 }, async () => {
  let killed = false;
  const child = { exitCode: null, signalCode: null, once: () => {}, kill: () => { killed = true; } };
  await assert.rejects(stopChild(child, { timeoutMs: 50 }), /Vite close timed out/);
  assert.equal(killed, true);
});

test('browser close errors remain failures after Vite cleanup', async () => {
  let siteClosed = false;
  const error = new Error('Chromium close failed');
  await assert.rejects(closeBrowserSite(
    { close: async () => { throw error; } },
    { close: async () => { siteClosed = true; } },
  ), error);
  assert.equal(siteClosed, true);
});
