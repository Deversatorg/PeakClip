const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');
// Каждый сценарий запускает прогон с одним видом: 720p, без вертикали.
const LOOKS = [['resolution', '720p'], ['vertical', 'off']];

// Baseline for step 6 (music and footage) before the lane and footage
// orchestration leave legacy.js: what the card sends to the burn request.

const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', 'base64');

function jobReply(jobId, change = clip => clip) {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', jobId)
    .replaceAll('<uuid:2>', `${jobId}-run`).replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  reply.clips = reply.clips.map((clip, index) => index === 0 ? change(clip) : clip);
  return reply;
}

/** Open the first clip of a finished job; `handlers` add or override API answers. */
async function openClip(t, jobId, reply, handlers, setup) {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return null; }
  const site = await startSite();
  const browser = await playwright.chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
  const burns = [];
  const state = await mockHome(page, site.base, {
    'POST /api/jobs': { status: 202, body: { job_id: jobId } },
    [`GET /api/jobs/${jobId}`]: { status: 200, body: reply },
    'POST /api/clips/rerender-title': request => {
      burns.push(request.postDataJSON());
      return { status: 400, body: { detail: 'test refusal' } };
    },
    ...handlers,
  });
  await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
  if (setup) await setup(page);
  await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
  await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '100%', null, { timeout: 15_000 });
  await page.locator('#clipDeck .cliptile').first().click();
  await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
  const card = page.locator('#clipStage .clip:not([hidden])');
  // Ctrl+Enter in the title field burns; the refusal keeps the card as it was.
  const burn = async () => {
    const before = burns.length;
    const sent = page.waitForResponse(response => response.request().method() === 'POST'
      && response.url().includes('/api/clips/rerender-title'));
    await card.locator('.clip__title-input').press('Control+Enter');
    await sent;
    // The refusal re-enables the field; the next burn may start only after that.
    await page.waitForFunction(() => !document.querySelector('#clipStage .clip:not([hidden]) .clip__title-input')?.disabled);
    assert.equal(burns.length, before + 1, 'one burn request per Ctrl+Enter');
    return burns[burns.length - 1];
  };
  const close = async () => { await closeBrowserSite(browser, site); };
  return { page, card, state, burn, close };
}

function fakeAudio(page) {
  return page.addInitScript(() => {
    window.__previewAudios = [];
    window.Audio = class PreviewAudio extends EventTarget {
      constructor() { super(); this.src = ''; this.currentTime = 0; this.volume = 1; this.paused = true;
        window.__previewAudios.push(this); }
      play() { this.paused = false; this.dispatchEvent(new Event('playing')); return Promise.resolve(); }
      pause() { this.paused = true; }
    };
  });
}

const TRACK = { id: 'chart-1', artist: 'Mira', title: 'Chart 1', position: 1,
  preview: '/files/music-burn-job/audio-1.mp3', tiktok: 'https://www.tiktok.com/music/example' };

function musicHandlers(burnAllowed) {
  return {
    'GET /api/music/trends': { status: 200, body: { tracks: [TRACK], burn: burnAllowed, full: false, stale: false } },
    'GET /api/music/peaks/chart-1': { status: 200, body: { duration: 30, peaks: [0.2, 0.8, 0.4] } },
  };
}

async function pickTrack(card) {
  await card.locator('.clip__tab[data-tab="music"]').click();
  await card.locator('.clip__track[data-track-id="chart-1"] .clip__track-pick').click();
  await card.locator('.clip__music-lane[data-state="ready"]').waitFor();
}

test('clearing the music tab stops its preview, forgets the pick and returns focus', { timeout: 90_000 }, async t => {
  const opened = await openClip(t, 'music-clear-job', jobReply('music-clear-job'), musicHandlers(true), fakeAudio);
  if (!opened) return;
  const { page, card, state, close } = opened;
  try {
    await pickTrack(card);
    await card.locator('.clip__music-solo').click();
    await page.waitForFunction(() => window.__previewAudios.some(audio => !audio.paused));

    await card.locator('.clip__tab-x[data-tab-clear="music"]').click();
    await page.waitForFunction(() => {
      const card = document.querySelector('#clipStage .clip:not([hidden])');
      return card?.querySelector('.clip__music-pick')?.hidden
        && document.activeElement === card.querySelector('.clip__tab[data-tab="music"]')
        && window.__previewAudios.every(audio => audio.paused);
    });
    assert.equal(await card.locator('.clip__track[data-track-id="chart-1"] .clip__track-pick')
      .getAttribute('aria-pressed'), 'false');
    assert.equal(await card.evaluate(element => localStorage.getItem(
      `peakclip:music:${element.dataset.runId}:${element.dataset.candidate}`)), null);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await close();
  }
});

test('the picked music fragment and its mix go into the burn request', { timeout: 90_000 }, async t => {
  const opened = await openClip(t, 'music-burn-job', jobReply('music-burn-job'), musicHandlers(true), fakeAudio);
  if (!opened) return;
  const { page, card, state, burn, close } = opened;
  try {
    const none = await burn();
    assert.equal(none.music, null, 'no track picked — the clip keeps its own sound');

    await pickTrack(card);
    const picked = await burn();
    assert.equal(picked.music.track_id, 'chart-1');
    assert.equal(picked.music.source, 'preview');
    assert.ok(picked.music.length > 0 && Number.isFinite(picked.music.start) && Number.isFinite(picked.music.offset),
      `fragment is set: ${JSON.stringify(picked.music)}`);

    const grip = card.locator('.clip__music-grip--r');
    await grip.focus();
    await grip.press('ArrowLeft');
    await card.locator('[data-music="volume"]').fill('0.4');
    const trimmed = await burn();
    assert.equal(Number((picked.music.length - trimmed.music.length).toFixed(3)), 0.5,
      'keyboard trim shortens the burned fragment by the same half second');
    assert.equal(trimmed.music.start, picked.music.start, 'trimming the end keeps the start');
    assert.equal(trimmed.music.volume, 0.4);

    const saved = await card.evaluate(element => localStorage.getItem(
      `peakclip:music:${element.dataset.runId}:${element.dataset.candidate}`));
    assert.equal(JSON.parse(saved).id, 'chart-1', 'the pick is remembered for this run and moment');

    await card.locator('.clip__music-burn').click();
    assert.equal((await burn()).music, null, 'unchecked «вшить» keeps the track out of the file');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await close();
  }
});

test('mouse gestures change the burned music fragment', { timeout: 90_000 }, async t => {
  const opened = await openClip(t, 'music-pointer-job',
    jobReply('music-pointer-job', clip => ({ ...clip, duration_s: 9.12 })), musicHandlers(true), fakeAudio);
  if (!opened) return;
  const { page, card, state, burn, close } = opened;
  try {
    await pickTrack(card);
    const first = (await burn()).music;
    const lane = card.locator('.clip__music-lane');
    // The title burn scrolls the card. Center the lane explicitly: a merely
    // "visible" lane can sit underneath the sticky download button.
    await lane.evaluate(element => element.scrollIntoView({ block: 'center', inline: 'center' }));
    const rect = await lane.boundingBox();
    const from = { x: rect.x + rect.width * 0.55, y: rect.y + rect.height / 2 };
    assert.equal(await page.evaluate(({ x, y }) =>
      !!document.elementFromPoint(x, y)?.closest('.clip__music-lane'), from), true,
    'pointer starts on the lane, not on a sticky control');
    await page.mouse.move(from.x, from.y);
    await page.mouse.down();
    await page.mouse.move(from.x - 50, from.y, { steps: 8 });
    await page.mouse.up();
    const slipped = (await burn()).music;
    assert.ok(slipped.start > first.start, 'dragging the ribbon left selects a later part of the track');
    assert.equal(slipped.length, first.length);

    const grip = card.locator('.clip__music-grip--r');
    await grip.evaluate(element => element.scrollIntoView({ block: 'center', inline: 'center' }));
    const gripRect = await grip.boundingBox();
    const gripFrom = { x: gripRect.x + gripRect.width / 2, y: gripRect.y + gripRect.height / 2 };
    assert.equal(await page.evaluate(({ x, y }) =>
      !!document.elementFromPoint(x, y)?.closest('.clip__music-grip--r'), gripFrom), true);
    await page.mouse.move(gripFrom.x, gripFrom.y);
    await page.mouse.down();
    await page.mouse.move(gripFrom.x - 30, gripFrom.y, { steps: 8 });
    await page.mouse.up();
    const trimmed = (await burn()).music;
    assert.ok(trimmed.length < slipped.length, 'dragging the right grip shortens the fragment');
    assert.equal(trimmed.start, slipped.start);

    const overview = card.locator('.clip__music-over');
    await overview.evaluate(element => element.scrollIntoView({ block: 'center', inline: 'center' }));
    const win = await card.locator('.clip__music-overwin').boundingBox();
    const winFrom = { x: win.x + win.width / 2, y: win.y + win.height / 2 };
    assert.equal(await page.evaluate(({ x, y }) =>
      !!document.elementFromPoint(x, y)?.closest('.clip__music-over'), winFrom), true);
    await page.mouse.move(winFrom.x, winFrom.y);
    await page.mouse.down();
    await page.mouse.move(winFrom.x + 25, winFrom.y, { steps: 8 });
    await page.mouse.up();
    const moved = (await burn()).music;
    assert.ok(moved.start > trimmed.start, 'dragging the overview window selects a later part');
    assert.equal(moved.length, trimmed.length);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await close();
  }
});

test('a server without music burning never sends the picked track', { timeout: 90_000 }, async t => {
  const opened = await openClip(t, 'music-noburn-job', jobReply('music-noburn-job'), musicHandlers(false), fakeAudio);
  if (!opened) return;
  const { card, state, burn, close } = opened;
  try {
    await pickTrack(card);
    assert.equal((await burn()).music, null, 'burn: false from the chart wins over the pick');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await close();
  }
});

/** Open a clip whose music pick is already in localStorage, with the catalog
 * switched on or off at build time (VITE_MUSIC_TRENDS_ENABLED). */
async function openWithRememberedPick(t, jobId, catalogOn) {
  const reply = jobReply(jobId);
  const memoryKey = `peakclip:music:${reply.run_id}:${reply.clips[0].candidate_id}`;
  const saved = JSON.stringify({ id: 'chart-1', artist: 'Mira', title: 'Chart 1', source: 'preview',
    start: 0, length: 10, offset: 0, volume: 0.6, clipVolume: 1 });
  const previous = process.env.VITE_MUSIC_TRENDS_ENABLED;
  process.env.VITE_MUSIC_TRENDS_ENABLED = catalogOn ? 'true' : 'false';
  try {
    return await openClip(t, jobId, reply, musicHandlers(true), async page => {
      await fakeAudio(page);
      await page.addInitScript(([key, value]) => localStorage.setItem(key, value), [memoryKey, saved]);
    });
  } finally {
    if (previous === undefined) delete process.env.VITE_MUSIC_TRENDS_ENABLED;
    else process.env.VITE_MUSIC_TRENDS_ENABLED = previous;
  }
}

test('a remembered music pick counts as unbaked while the catalog is on', { timeout: 90_000 }, async t => {
  const opened = await openWithRememberedPick(t, 'music-memory-on-job', true);
  if (!opened) return;
  const { card, close } = opened;
  try {
    assert.equal(await card.locator('.clip__tab[data-tab="music"]').count(), 1);
    assert.match(await card.locator('.clip__dl-note').textContent(), /музыка/,
      'control: the remembered pick is restored and would go into the file');
  } finally {
    await close();
  }
});

test('with the music catalog off a remembered pick is not shown, burned or counted as unbaked', { timeout: 90_000 }, async t => {
  const opened = await openWithRememberedPick(t, 'music-memory-off-job', false);
  if (!opened) return;
  const { card, state, burn, close } = opened;
  try {
    assert.equal(await card.locator('.clip__tab[data-tab="music"]').count(), 0, 'no music tab without the catalog');
    assert.doesNotMatch(await card.locator('.clip__dl-note').textContent(), /музыка/,
      'the download button does not ask to burn a track nobody can see');
    assert.equal((await burn()).music, null);
    assert.deepEqual(state.seen.filter(request => request.path.startsWith('/api/music/')), [],
      'the page never asks the music catalog');
    assert.deepEqual(state.errors, []);
  } finally {
    await close();
  }
});

const FOOTAGE_ITEMS = [
  { id: 'preset-1', title: 'Rain Loop', category: 'games', kind: 'preset', media_type: 'video', duration: 18, ready: true, has_audio: true },
  { id: 'raw-1', title: 'Raw Loop', category: 'games', kind: 'preset', media_type: 'video', duration: 40, ready: false, has_audio: true },
  { id: 'own-1', title: 'My Loop', category: 'own', kind: 'own', media_type: 'video', duration: 10, ready: true, has_audio: true },
];

function footageRoutes(page) {
  return page.route('**/api/footage/*/{thumb,preview,teaser}', route => route.fulfill({ status: 200,
    contentType: route.request().url().endsWith('/thumb') ? 'image/png' : 'video/mp4',
    body: route.request().url().endsWith('/thumb') ? PNG : VIDEO }));
}

test('footage layout goes into the burn request, prepares raw clips and clears after deletion', { timeout: 90_000 }, async t => {
  const reply = jobReply('footage-burn-job', clip => ({ ...clip,
    vertical_url: '/files/footage-burn-job/vertical.mp4', vertical_mode: 'split' }));
  let deleted = false;
  let releasePrepare;
  const prepareGate = new Promise(resolve => { releasePrepare = resolve; });
  const opened = await openClip(t, 'footage-burn-job', reply, {
    'GET /api/footage': () => ({ status: 200, body: { upload_mb: 500, links: false,
      items: FOOTAGE_ITEMS.filter(item => !(deleted && item.id === 'own-1')) } }),
    'POST /api/footage/raw-1/prepare': async () => {
      await prepareGate;
      return { status: 200, body: { ok: true, duration: 40, has_audio: false } };
    },
    'DELETE /api/footage/own-1': () => { deleted = true; return { status: 200, body: { ok: true } }; },
  }, footageRoutes);
  if (!opened) return;
  const { page, card, state, burn, close } = opened;
  try {
    await card.locator('.clip__tab[data-tab="footage"]').click();
    await card.locator('.clip__foot-chip[data-cat="all"]').click();
    await card.locator('.clip__foot-tilebtn[data-foot-id="preset-1"]').click();
    await card.locator('.clip__foot-posbtn[data-position="top"]').click();
    await card.locator('[data-foot="share"]').fill('0.5');
    const laid = await burn();
    assert.equal(laid.footage.id, 'preset-1');
    assert.equal(laid.footage.position, 'top');
    assert.equal(laid.footage.share, 0.5);

    // A raw preset is prepared on the server first; the layout carries over.
    await card.locator('.clip__foot-tilebtn[data-foot-id="raw-1"]').click();
    await card.locator('.clip__foot-status.is-busy').waitFor();
    assert.equal(state.seen.filter(request => request.path === '/api/footage/raw-1/prepare').length, 1);
    releasePrepare();
    await card.locator('.clip__foot-status.is-busy').waitFor({ state: 'detached' });
    const prepared = await burn();
    assert.equal(prepared.footage.id, 'raw-1');
    assert.equal(prepared.footage.position, 'top', 'the new clip keeps the chosen layout');
    assert.equal(prepared.footage.share, 0.5);

    // Deleting the clip that is in the frame takes it out of the burn as well.
    await card.locator('.clip__foot-chip[data-cat="own"]').click();
    await card.locator('.clip__foot-tilebtn[data-foot-id="own-1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__foot-pick-name')?.textContent === 'My Loop');
    const deleteButton = card.locator('.clip__foot-del[data-foot-id="own-1"]');
    await deleteButton.click();
    await deleteButton.click();
    await page.waitForFunction(() => !document.querySelector('#clipStage .clip:not([hidden]) .clip__foot-del[data-foot-id="own-1"]'));
    assert.equal(await card.locator('.clip__foot-pick').isVisible(), false);
    assert.equal((await burn()).footage, null, 'a deleted clip is not sent to the burn');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await close();
  }
});

test('a library tile plays its teaser on hover or focus and releases it on leave', { timeout: 90_000 }, async t => {
  const opened = await openClip(t, 'footage-teaser-job', jobReply('footage-teaser-job', clip => ({ ...clip,
    vertical_url: '/files/footage-teaser-job/vertical.mp4', vertical_mode: 'split' })), {
    'GET /api/footage': { status: 200, body: { upload_mb: 500, links: false, items: FOOTAGE_ITEMS } },
  }, footageRoutes);
  if (!opened) return;
  const { page, card, state, close } = opened;
  const teaser = id => card.locator(`.clip__foot-tilebtn[data-foot-id="${id}"] .clip__foot-teaser`);
  try {
    await card.locator('.clip__tab[data-tab="footage"]').click();
    await card.locator('.clip__foot-chip[data-cat="all"]').click();
    const tile = card.locator('.clip__foot-tilebtn[data-foot-id="preset-1"]');
    await tile.hover();
    await teaser('preset-1').waitFor({ state: 'attached' });
    assert.match(await teaser('preset-1').getAttribute('src'), /\/api\/footage\/preset-1\/teaser$/);
    assert.equal(await teaser('preset-1').evaluate(video => video.muted && video.loop), true);
    await card.locator('.clip__foot-chips').hover();
    await teaser('preset-1').waitFor({ state: 'detached' });

    await card.locator('.clip__foot-tilebtn[data-foot-id="raw-1"]').focus();
    await teaser('raw-1').waitFor({ state: 'attached' });
    await card.locator('.clip__foot-chip[data-cat="all"]').focus();
    await teaser('raw-1').waitFor({ state: 'detached' });

    await page.emulateMedia({ reducedMotion: 'reduce' });
    await tile.hover();
    await page.waitForTimeout(500);
    assert.equal(await teaser('preset-1').count(), 0, 'no motion when the system asks for less');
    assert.deepEqual(state.errors, []);
  } finally {
    await close();
  }
});

const UPLOADED = { id: 'own-new', title: 'New Loop', category: 'own', kind: 'own', media_type: 'video',
  duration: 5, ready: true, has_audio: true };

/** A held upload: the reply goes out only after `release()`. */
function heldUpload() {
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  let uploaded = false;
  const handlers = {
    'GET /api/footage': () => ({ status: 200, body: { upload_mb: 500, links: false,
      items: uploaded ? [...FOOTAGE_ITEMS, UPLOADED] : FOOTAGE_ITEMS } }),
    'POST /api/footage/upload': async () => {
      await gate;
      uploaded = true;
      return { status: 200, body: UPLOADED };
    },
  };
  return { handlers, release: () => release() };
}

async function startUpload(page, card) {
  await card.locator('.clip__tab[data-tab="footage"]').click();
  // The upload form lives in the «own» section of the library.
  await card.locator('.clip__foot-chip[data-cat="own"]').click();
  await card.locator('.clip__foot-add > summary').click();
  const sent = page.waitForRequest(request => request.url().endsWith('/api/footage/upload'));
  await card.locator('.clip__foot-file').setInputFiles({ name: 'mine.mp4', mimeType: 'video/mp4', buffer: VIDEO });
  await sent;
  await card.locator('.clip__foot-addstatus.is-busy').waitFor();
}

test('a late upload reply after an account switch neither picks the clip nor reports success', { timeout: 90_000 }, async t => {
  const held = heldUpload();
  const opened = await openClip(t, 'footage-upload-account-job', jobReply('footage-upload-account-job', clip => ({ ...clip,
    vertical_url: '/files/footage-upload-account-job/vertical.mp4', vertical_mode: 'split' })), held.handlers, footageRoutes);
  if (!opened) return;
  const { page, card, state, close } = opened;
  try {
    await startUpload(page, card);
    // Switching the account resets the run view: the card itself goes away.
    await page.evaluate(() => window.dispatchEvent(new Event('peakclip:account')));
    const libraryLoads = () => state.seen.filter(request => request.method === 'GET' && request.path === '/api/footage').length;
    const loadsBefore = libraryLoads();
    const answered = page.waitForResponse(response => response.url().endsWith('/api/footage/upload'));
    held.release();
    await answered;
    // Give the reply handler and any follow-up catalog load time to run.
    await page.waitForTimeout(1_000);
    assert.equal(libraryLoads(), loadsBefore, 'the old account’s reply does not reload the library');
    assert.equal(await page.evaluate(() => [...document.querySelectorAll('.clip__foot-pick-name')]
      .some(name => name.textContent === 'New Loop')), false, 'the old account’s upload is not put into any frame');
    assert.equal(await page.evaluate(() => document.body.textContent.includes('Добавлено в библиотеку.')), false);
    assert.deepEqual(state.errors, []);
  } finally {
    await close();
  }
});

test('a late upload reply goes to the clip it was started from, not the one open now', { timeout: 90_000 }, async t => {
  const held = heldUpload();
  const reply = jobReply('footage-upload-card-job');
  reply.clips = reply.clips.map(clip => ({ ...clip,
    vertical_url: `/files/footage-upload-card-job/${clip.candidate_id || 'clip'}-vertical.mp4`, vertical_mode: 'split' }));
  const opened = await openClip(t, 'footage-upload-card-job', reply, held.handlers, footageRoutes);
  if (!opened) return;
  const { page, card, state, close } = opened;
  try {
    assert.ok(reply.clips.length > 1, 'the job has a second clip to switch to');
    const startedKey = await card.getAttribute('data-clip-key');
    await startUpload(page, card);
    await page.locator('#clipStageNext').click();
    await page.waitForFunction(key => document.querySelector('#clipStage .clip:not([hidden])')?.dataset.clipKey !== key, startedKey);
    const answered = page.waitForResponse(response => response.url().endsWith('/api/footage/upload'));
    held.release();
    await answered;
    const started = page.locator(`#clipsList .clip[data-clip-key="${startedKey}"]`);
    await page.waitForFunction(key => document.querySelector(`#clipsList .clip[data-clip-key="${key}"] .clip__foot-pick-name`)?.textContent === 'New Loop', startedKey);
    assert.equal(await started.locator('.clip__foot-pick-name').textContent(), 'New Loop');
    const nowOpen = page.locator('#clipStage .clip:not([hidden])');
    assert.equal(await nowOpen.locator('.clip__foot-pick').isVisible(), false, 'the clip opened meanwhile keeps its frame');
    assert.deepEqual(state.errors, []);
  } finally {
    await close();
  }
});
