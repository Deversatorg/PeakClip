import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';

test('failed signed URL refresh can retry after the API recovers', async () => {
  const source = await readFile(new URL('../src/legacy.js', import.meta.url), 'utf8');
  const match = source.match(/function refreshExpiredMedia\(event\) \{[\s\S]*?\n\}/);
  assert.ok(match, 'refreshExpiredMedia remains available in legacy.js');

  const listeners = new Map();
  class Video {
    constructor() {
      this.dataset = { fileId: 'clip-123' };
      this.currentTime = 12.5;
      this.src = '/files/expired.mp4';
    }
    addEventListener(type, callback, options = {}) {
      const entries = listeners.get(type) || [];
      entries.push({ callback, once: Boolean(options.once) });
      listeners.set(type, entries);
    }
    removeEventListener(type, callback) {
      listeners.set(type, (listeners.get(type) || []).filter((entry) => entry.callback !== callback));
    }
    emit(type) {
      const entries = [...(listeners.get(type) || [])];
      for (const entry of entries) {
        entry.callback({ target: this });
        if (entry.once) this.removeEventListener(type, entry.callback);
      }
    }
  }

  const replies = [
    { ok: false },
    { ok: true, json: async () => ({ url: 'https://storage.example/fresh.mp4' }) },
    { ok: true, json: async () => ({ url: 'https://storage.example/fresher.mp4' }) },
  ];
  let requests = 0;
  const context = {
    HTMLVideoElement: Video,
    encodeURIComponent,
    fetch: async () => { requests += 1; return replies.shift(); },
  };
  const refreshExpiredMedia = vm.runInNewContext(`${match[0]}\nrefreshExpiredMedia`, context);
  const player = new Video();
  const trigger = () => refreshExpiredMedia({ target: player });
  const settle = () => new Promise((resolve) => setImmediate(resolve));

  trigger();
  assert.equal(player.dataset.refreshed, '1');
  await settle();
  assert.equal(player.dataset.refreshed, undefined, 'failed API response clears retry guard');

  trigger();
  await settle();
  assert.equal(player.src, 'https://storage.example/fresh.mp4#t=12.5');
  assert.equal(player.dataset.refreshed, '1');

  player.emit('error');
  assert.equal(player.dataset.refreshed, undefined, 'failed replacement URL clears retry guard');

  trigger();
  await settle();
  assert.equal(requests, 3);
  assert.equal(player.src, 'https://storage.example/fresher.mp4#t=12.5');

  player.emit('loadeddata');
  assert.equal(player.dataset.refreshed, undefined);
});
