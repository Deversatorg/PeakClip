import { describe, expect, it, vi } from 'vitest';
import { createSubtitleOverlay } from './subtitleOverlay.js';

function deferred<T = void>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function harness({ ready = Promise.resolve() } = {}) {
  const video = { videoWidth: 640, videoHeight: 360, currentTime: 2 };
  const jassub = {
    ready,
    renderer: { addFonts: vi.fn(async () => {}), setTrack: vi.fn(async () => {}) },
    destroy: vi.fn(async () => {}),
  };
  const JASSUB = vi.fn(function MockJassub() { return jassub; });
  const overlay = createSubtitleOverlay({
    load: async () => ({ JASSUB }),
    getTrack: async ({ style }) => ({ ass: style, fonts: [] }),
    render: vi.fn(async () => {}),
  });
  return { video, jassub, JASSUB, overlay };
}

describe('subtitle overlay lifecycle', () => {
  it('P 086a6c8: the footage layer gets its own canvas and replaces the plain renderer', async () => {
    const { video, jassub, JASSUB, overlay } = harness();
    await expect(overlay.show(video, { style: 'plain' })).resolves.toBe('shown');
    const canvas = { isConnected: true, remove: vi.fn() };
    const createCanvas = vi.fn(() => canvas);
    await expect(overlay.show(video, { style: 'composite' }, createCanvas)).resolves.toBe('shown');
    expect(jassub.destroy).toHaveBeenCalledOnce();
    expect(createCanvas).toHaveBeenCalledOnce();
    expect(JASSUB).toHaveBeenLastCalledWith(expect.objectContaining({ canvas, subContent: 'composite' }));
    await expect(overlay.show(video, { style: 'next' }, createCanvas)).resolves.toBe('shown');
    expect(createCanvas).toHaveBeenCalledOnce();
  });

  it('P 086a6c8: a renderer that fails on its canvas removes that canvas', async () => {
    const { video, overlay } = harness({ ready: Promise.reject(new Error('no wasm')) });
    const canvas = { isConnected: true, remove: vi.fn() };
    await expect(overlay.show(video, { style: 'x' }, () => canvas)).resolves.toBe('failed');
    expect(canvas.remove).toHaveBeenCalledOnce();
  });

  it('waits for initial readiness before applying the latest same-video track', async () => {
    const ready = deferred();
    const { video, jassub, JASSUB, overlay } = harness({ ready: ready.promise });
    const first = overlay.show(video, { style: 'first' });
    await vi.waitFor(() => expect(JASSUB).toHaveBeenCalledTimes(1));
    const second = overlay.show(video, { style: 'latest' });
    await vi.waitFor(() => expect(JASSUB).toHaveBeenCalledTimes(1));

    expect(JASSUB).toHaveBeenCalledTimes(1);
    expect(jassub.renderer.setTrack).not.toHaveBeenCalled();
    ready.resolve();

    await expect(first).resolves.toBe('stale');
    await expect(second).resolves.toBe('shown');
    expect(jassub.renderer.setTrack).toHaveBeenCalledOnce();
    expect(jassub.renderer.setTrack).toHaveBeenCalledWith('latest');
  });

  it('does not let hide during readiness resurrect the overlay', async () => {
    const ready = deferred();
    const { video, jassub, JASSUB, overlay } = harness({ ready: ready.promise });
    const showing = overlay.show(video, { style: 'one' });
    await vi.waitFor(() => expect(JASSUB).toHaveBeenCalledTimes(1));
    const hiding = overlay.hide();
    expect(overlay.isOn(video)).toBe(true);
    ready.resolve();

    await expect(showing).resolves.toBe('stale');
    await hiding;
    expect(overlay.isOn(video)).toBe(false);
    expect(jassub.destroy).toHaveBeenCalledOnce();
  });

  it('serializes overlapping font registration and applies the newest track afterward', async () => {
    const addingFonts = deferred();
    const video = { videoWidth: 640, videoHeight: 360, currentTime: 0 };
    const jassub = {
      ready: Promise.resolve(),
      renderer: { addFonts: vi.fn(() => addingFonts.promise), setTrack: vi.fn(async () => {}) },
      destroy: vi.fn(async () => {}),
    };
    const JASSUB = vi.fn(function MockJassub() { return jassub; });
    const overlay = createSubtitleOverlay({
      load: async () => ({ JASSUB }),
      getTrack: async ({ style }) => ({ ass: style, fonts: style === 'base' ? [] : ['/font.ttf'] }),
      render: async () => {},
    });
    await overlay.show(video, { style: 'base' });
    const first = overlay.show(video, { style: 'font-pending' });
    await vi.waitFor(() => expect(jassub.renderer.addFonts).toHaveBeenCalledOnce());
    const latest = overlay.show(video, { style: 'latest' });
    await vi.waitFor(() => expect(jassub.renderer.setTrack).not.toHaveBeenCalled());
    addingFonts.resolve();

    await expect(first).resolves.toBe('stale');
    await expect(latest).resolves.toBe('shown');
    expect(jassub.renderer.setTrack).toHaveBeenCalledOnce();
    expect(jassub.renderer.setTrack).toHaveBeenCalledWith('latest');
  });

  it('does not construct a superseded video after old renderer teardown', async () => {
    const destroying = deferred();
    const old = {
      ready: Promise.resolve(), renderer: { addFonts: vi.fn(), setTrack: vi.fn() },
      destroy: vi.fn(() => destroying.promise),
    };
    const replacement = {
      ready: Promise.resolve(), renderer: { addFonts: vi.fn(), setTrack: vi.fn() },
      destroy: vi.fn(async () => {}),
    };
    const instances = [old, replacement];
    const seenVideos: unknown[] = [];
    const JASSUB = vi.fn(function MockJassub(options: { video: unknown }) {
      seenVideos.push(options.video);
      return instances.shift();
    });
    const overlay = createSubtitleOverlay({
      load: async () => ({ JASSUB }),
      getTrack: async ({ style }) => ({ ass: style, fonts: [] }),
      render: async () => {},
    });
    const firstVideo = { videoWidth: 640 };
    const staleVideo = { videoWidth: 640 };
    const latestVideo = { videoWidth: 640 };
    await overlay.show(firstVideo, { style: 'first' });
    const stale = overlay.show(staleVideo, { style: 'stale' });
    await vi.waitFor(() => expect(old.destroy).toHaveBeenCalledOnce());
    const latest = overlay.show(latestVideo, { style: 'latest' });
    destroying.resolve();

    await expect(stale).resolves.toBe('stale');
    await expect(latest).resolves.toBe('shown');
    expect(JASSUB).toHaveBeenCalledTimes(2);
    expect(seenVideos[1]).toBe(latestVideo);
  });

  it('does not destroy a replacement renderer when an older renderer operation fails', async () => {
    const setTrack = deferred();
    const video = { videoWidth: 640, videoHeight: 360, currentTime: 0 };
    const old = {
      ready: Promise.resolve(), renderer: { addFonts: vi.fn(async () => {}), setTrack: vi.fn(() => setTrack.promise) },
      destroy: vi.fn(async () => {}),
    };
    const replacement = {
      ready: Promise.resolve(), renderer: { addFonts: vi.fn(async () => {}), setTrack: vi.fn(async () => {}) },
      destroy: vi.fn(async () => {}),
    };
    const instances = [old, replacement];
    const JASSUB = vi.fn(function MockJassub() { return instances.shift()!; });
    let request = 0;
    const overlay = createSubtitleOverlay({
      load: async () => ({ JASSUB }),
      getTrack: async () => ({ ass: `track-${++request}`, fonts: [] }),
      render: async () => {},
    });
    await overlay.show(video, { style: 'initial' });
    const stale = overlay.show(video, { style: 'old-pending' });
    await vi.waitFor(() => expect(request).toBe(2));
    await vi.waitFor(() => expect(old.renderer.setTrack).toHaveBeenCalledOnce());
    const latest = overlay.show({ ...video }, { style: 'new-video' });
    await vi.waitFor(() => expect(request).toBe(3));
    setTrack.reject(new Error('renderer failed'));

    await expect(stale).resolves.toBe('stale');
    await expect(latest).resolves.toBe('shown');
    expect(old.destroy).toHaveBeenCalledOnce();
    expect(replacement.destroy).not.toHaveBeenCalled();
    expect(overlay.isOn(video)).toBe(false);
  });
});
