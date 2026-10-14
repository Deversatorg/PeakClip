// Private subtitle tracks must be fetched again after an account switch.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const path = require('node:path');

test('account changes clear cached subtitle tracks', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/subtitleOverlay.js'));
  const original = { fetch: global.fetch, window: global.window };
  const accountEvents = new EventTarget();
  const requests = [];
  global.window = accountEvents;
  global.fetch = async url => {
    requests.push(url);
    return new Response(JSON.stringify({ ass: `private transcript ${requests.length}` }), {
      headers: { 'content-type': 'application/json' },
    });
  };

  try {
    const { subtitleTrack } = await import(`${moduleUrl.href}?test=account-cache`);
    const params = { clip: '/files/run-a/clip.mp4', style: 'marker_box', target: 'vertical', position: 'top' };
    const first = await subtitleTrack(params);
    assert.equal(first.ass, 'private transcript 1');
    assert.equal(requests.length, 1);

    accountEvents.dispatchEvent(new Event('peakclip:account'));

    const afterSwitch = await subtitleTrack(params);
    assert.equal(afterSwitch.ass, 'private transcript 2');
    assert.equal(requests.length, 2, 'same URL rechecks the new account session');
  } finally {
    global.fetch = original.fetch;
    if (original.window === undefined) delete global.window;
    else global.window = original.window;
  }
});

test('a failed old-account request cannot evict the new account track', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/subtitleOverlay.js'));
  const original = { fetch: global.fetch, window: global.window };
  const accountEvents = new EventTarget();
  const requests = [];
  const pending = [];
  global.window = accountEvents;
  global.fetch = url => {
    requests.push(url);
    return new Promise(resolve => pending.push(resolve));
  };

  try {
    const { subtitleTrack } = await import(`${moduleUrl.href}?test=account-cache-race`);
    const params = { clip: '/files/run-a/clip.mp4', style: 'marker_box', target: 'vertical', position: 'top' };
    const oldTrack = subtitleTrack(params);
    accountEvents.dispatchEvent(new Event('peakclip:account'));
    const newTrack = subtitleTrack(params);
    assert.equal(requests.length, 2, 'new session starts a fresh request');

    pending[0](new Response('unauthorized', { status: 401 }));
    assert.equal(await oldTrack, null);
    pending[1](new Response(JSON.stringify({ ass: 'new account transcript' }), {
      headers: { 'content-type': 'application/json' },
    }));
    assert.equal((await newTrack).ass, 'new account transcript');

    const cachedNewTrack = subtitleTrack(params);
    assert.equal(requests.length, 2, 'old failure does not evict the newer cache entry');
    assert.equal((await cachedNewTrack).ass, 'new account transcript');
  } finally {
    global.fetch = original.fetch;
    if (original.window === undefined) delete global.window;
    else global.window = original.window;
  }
});
