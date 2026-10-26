import { afterEach, beforeEach, expect, it, vi } from 'vitest';

// Субтитры клипа — расшифровка речи из чужого прогона. После смены аккаунта
// тот же адрес обязан снова пройти проверку доступа (P10).
const params = { clip: '/files/run-a/clip.mp4', style: 'marker_box', target: 'vertical', position: 'top' };

type Overlay = typeof import('./subtitleOverlay.js');
let requests: string[];

beforeEach(() => {
  vi.resetModules();
  requests = [];
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function load(): Promise<Overlay> {
  return import('./subtitleOverlay.js');
}

const json = (body: unknown) => new Response(JSON.stringify(body), {
  headers: { 'content-type': 'application/json' },
});

it('fetches a cached track again after the account changes', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    requests.push(url);
    return json({ ass: `transcript ${requests.length}` });
  }));
  const { subtitleTrack } = await load();

  expect((await subtitleTrack(params)).ass).toBe('transcript 1');
  expect((await subtitleTrack(params)).ass).toBe('transcript 1');
  expect(requests).toHaveLength(1);

  window.dispatchEvent(new Event('peakclip:account'));
  expect((await subtitleTrack(params)).ass).toBe('transcript 2');
  expect(requests).toHaveLength(2);
  expect(requests[1]).toBe(requests[0]);
});

it('a failed request of the old account does not evict the new account track', async () => {
  const pending: Array<(response: Response) => void> = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    requests.push(url);
    return new Promise<Response>(resolve => pending.push(resolve));
  }));
  const { subtitleTrack } = await load();

  const oldTrack = subtitleTrack(params);
  window.dispatchEvent(new Event('peakclip:account'));
  const newTrack = subtitleTrack(params);
  expect(requests).toHaveLength(2);

  pending[0]!(new Response('unauthorized', { status: 401 }));
  expect(await oldTrack).toBeNull();
  pending[1]!(json({ ass: 'new account transcript' }));
  expect((await newTrack).ass).toBe('new account transcript');

  expect((await subtitleTrack(params)).ass).toBe('new account transcript');
  expect(requests).toHaveLength(2);
});

it('a failed request is retried on the next show', async () => {
  let fail = true;
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    requests.push(url);
    return fail ? new Response('busy', { status: 503 }) : json({ ass: 'ok' });
  }));
  const { subtitleTrack } = await load();

  expect(await subtitleTrack(params)).toBeNull();
  fail = false;
  expect((await subtitleTrack(params)).ass).toBe('ok');
  expect(requests).toHaveLength(2);
});
