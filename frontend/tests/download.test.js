import assert from 'node:assert/strict';
import test from 'node:test';
import { forceDownload } from '../src/download.js';

test('401 download requests sign-in without opening the protected URL', async (context) => {
  const original = {
    fetch: globalThis.fetch,
    window: globalThis.window,
    document: globalThis.document,
    CustomEvent: globalThis.CustomEvent,
  };
  context.after(() => {
    for (const [key, value] of Object.entries(original)) {
      if (value === undefined) delete globalThis[key];
      else globalThis[key] = value;
    }
  });

  let event;
  let dispatches = 0;
  let clicks = 0;
  globalThis.fetch = async () => ({ status: 401, ok: false });
  globalThis.window = {
    location: { href: 'https://peakclip.example/history', origin: 'https://peakclip.example' },
    dispatchEvent(value) { event = value; dispatches += 1; },
  };
  globalThis.CustomEvent = class {
    constructor(type, options) {
      this.type = type;
      this.detail = options?.detail;
    }
  };
  globalThis.document = {
    createElement() {
      return { click() { clicks += 1; }, remove() {} };
    },
    body: { appendChild() {} },
  };

  const result = await forceDownload('/api/clips/expired/download');

  assert.equal(result, false);
  assert.equal(event?.type, 'peakclip:need-account');
  assert.deepEqual(event?.detail, { reason: 'download' });
  assert.equal(clicks, 0);

  const originalWarn = console.warn;
  console.warn = () => {};
  try {
    // M 8в (owner decision): a refusal stays a refusal; the link is not opened
    // inline. Production opened it here; only its 401 sign-in rule is ported.
    const signedResult = await forceDownload('https://storage.example/clip.mp4');
    assert.equal(signedResult, false);
    assert.equal(event?.detail?.reason, 'download');
    assert.equal(dispatches, 1);
    assert.equal(clicks, 0);

    // The API redirects to signed S3 media. A storage-side 401 is not an
    // expired PeakClip session, even though the original route was /api/.
    globalThis.fetch = async () => ({
      status: 401, ok: false, url: 'https://storage.example/expired.mp4',
    });
    const redirectedResult = await forceDownload('/api/clips/expired/download');
    assert.equal(redirectedResult, false);
    assert.equal(dispatches, 1);
    assert.equal(clicks, 0);
  } finally {
    console.warn = originalWarn;
  }
});
