// Static subtitle fallback: one frame per seek, no stale layer after closing.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const path = require('node:path');

test('fallback deduplicates pause and seek, hides on play, and cleans up', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/subtitleOverlay.js'));
  const { showSubtitleFallback, hideSubtitles } = await import(moduleUrl.href);
  const original = { fetch: global.fetch, document: global.document };
  const images = [];
  const box = {
    querySelector: () => null,
    insertBefore(image) { images.push(image); },
  };
  global.document = {
    createElement: () => ({
      dataset: {}, hidden: true, setAttribute() {},
      remove() { images.splice(images.indexOf(this), 1); },
    }),
  };
  const video = new EventTarget();
  video.currentTime = 0.75;
  video.paused = false;
  video.pause = () => { video.paused = true; video.dispatchEvent(new Event('pause')); };
  const requests = [];
  let finishFirst;
  let finishSecond;
  const secondReady = new Promise(resolve => { finishSecond = resolve; });
  let successfulFrames = 0;
  global.fetch = (url, options) => {
    requests.push({ url, signal: options.signal });
    if (requests.length === 1) {
      return new Promise(resolve => { finishFirst = () => resolve(new Response(new Blob(['png']))); });
    }
    return Promise.resolve(new Response(new Blob(['png'])));
  };
  try {
    const first = showSubtitleFallback(video,
      { clip: '/files/run/clip.mp4', style: 'marker_box', target: 'vertical', position: 'top' },
      box, failed => {
        if (!failed && ++successfulFrames === 2) finishSecond();
      });
    video.dispatchEvent(new Event('seeked'));
    video.dispatchEvent(new Event('pause'));
    assert.equal(requests.length, 1, 'pause/seek at the same time shares the in-flight request');
    finishFirst();
    assert.equal(await first, 'shown');
    assert.equal(images.length, 1);
    assert.equal(images[0].hidden, false);

    video.paused = false;
    video.dispatchEvent(new Event('play'));
    assert.equal(images[0].hidden, true, 'old captions are hidden during playback');
    video.currentTime = 1.25;
    video.paused = true;
    video.dispatchEvent(new Event('seeked'));
    await secondReady;
    assert.equal(requests.length, 2);
    assert.match(requests[1].url, /t=1\.25/);
    assert.equal(images[0].hidden, false);
    video.currentTime = 1.26;
    video.dispatchEvent(new Event('seeked'));
    await new Promise(resolve => setTimeout(resolve, 220));
    assert.equal(requests.length, 2, 'nearby seeks reuse the same quarter-second frame');

    await hideSubtitles();
    assert.equal(images.length, 0);
    assert.equal(requests[1].signal.aborted, true);
    video.dispatchEvent(new Event('seeked'));
    assert.equal(requests.length, 2, 'closed clip has no listener left');
  } finally {
    await hideSubtitles();
    global.fetch = original.fetch;
    global.document = original.document;
  }
});
