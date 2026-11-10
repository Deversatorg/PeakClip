// Этап 5, порция 5.2: один вход в редактор из истории (editorHost).
// M03 целиком: побеждает последний клик того же аккаунта, а уход со страницы
// во время открытия ничего не делает от имени ушедшей страницы.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

// Снятого ответа GET /api/runs в каталоге нет (pending): история синтетическая,
// по форме ответа сервера (pages/profile/historyModel).
function historyRun(runId, title, bare = false) {
  return { runId, title: `Run ${runId}`, sourceUrl: 'https://twitch.tv/videos/1', platform: 'twitch',
    status: 'done', startedAt: '2026-10-12T10:00:00Z', vodDurationSec: 600, elapsedSec: 20,
    reranker: 'off', expiresAt: null, pinned: false, pinnedAt: null,
    clips: [{ key: `clip-${runId}`, favorite: false, candidateId: 'c1', atSec: 10, durationSec: 15,
      title, vertical: 'off', subtitleStyle: '', resolution: '720p', burnSubs: false, bare, thumb: null,
      url: `/files/${runId}/a.mp4`, mainUrl: `/files/${runId}/a.mp4`, downloadUrl: `/files/${runId}/a.mp4`,
      clipIds: {} }] };
}

function jobReply(runId, title) {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', runId));
  reply.run_id = runId;
  reply.clips = reply.clips.slice(0, 1).map(clip => ({ ...clip, candidate_id: 'c1', title }));
  return reply;
}

function held() {
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  let started;
  const seen = new Promise(resolve => { started = resolve; });
  return { gate, release: () => release(), seen, started: () => started() };
}

async function within(promise, what, state, ms = 10_000) {
  let timer
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(`${what} did not happen: ${JSON.stringify({
        seen: state.seen.map(r => `${r.method} ${r.path}`), unexpected: state.unexpected, errors: state.errors })}`)), ms)
    })])
  } finally { clearTimeout(timer) }
}

async function openHistory(page, base, runs, jobs) {
  const state = await mockHome(page, base, {
    'GET /api/runs': { status: 200, body: { runs, total: runs.length, active: null } },
    'GET /api/account/storage': { status: 200, body: { outputBytes: 0, cacheBytes: 0, freeBytes: 0 } },
    'GET /api/auth/legal': { status: 200, body: { published: false } },
    ...jobs,
  });
  await page.goto(`${base}/profile`, { waitUntil: 'domcontentloaded' });
  await page.locator('.prof__cliptoggle').first().waitFor({ timeout: 10_000 });
  for (const toggle of await page.locator('.prof__cliptoggle').all()) await toggle.click();
  return state;
}

const browserTest = (name, body) => test(name, { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') throw new Error('Playwright is required');
    t.skip('Playwright не установлен'); return;
  }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    await page.route('**/files/**', route => route.abort());
    await body(page, site.base);
  } finally {
    await closeBrowserSite(browser, site);
  }
});

browserTest('M03: clip A, then clip B of the same account — the late answer for A changes nothing', async (page, base) => {
  const slowA = held();
  const state = await openHistory(page, base, [historyRun('hist-run-a', 'History clip A'),
    historyRun('hist-run-b', 'History clip B')], {
    'GET /api/jobs/hist-run-a': async () => { slowA.started(); await slowA.gate;
      return { status: 200, body: jobReply('hist-run-a', 'Editor clip A') }; },
    'GET /api/jobs/hist-run-b': { status: 200, body: jobReply('hist-run-b', 'Editor clip B') },
  });
  const edit = title => page.locator('.clipline').filter({ hasText: title })
    .getByRole('button', { name: 'Редактировать' });
  await edit('History clip A').click();
  await within(slowA.seen, 'GET of run A', state);
  await edit('History clip B').click();
  await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
  await page.locator('#clipStage .clip:not([hidden]) .clip__title-input').waitFor();
  assert.equal(await page.locator('#clipStage .clip:not([hidden]) .clip__title-input').inputValue(), 'Editor clip B');
  slowA.release();
  await page.waitForTimeout(300);
  assert.equal(await page.locator('#clipStage .clip:not([hidden]) .clip__title-input').inputValue(), 'Editor clip B',
    'the earlier click must not replace the clip opened last');
  assert.deepEqual(state.errors, []);
});

browserTest('M03: leaving history while «burn and download» opens a clip sends nothing afterwards', async (page, base) => {
  const slow = held();
  const state = await openHistory(page, base, [historyRun('hist-run-burn', 'Bare history clip', true)], {
    'GET /api/jobs/hist-run-burn': async () => { slow.started(); await slow.gate;
      return { status: 200, body: jobReply('hist-run-burn', 'Bare editor clip') }; },
  });
  await page.getByRole('button', { name: /Скачать/ }).first().click();
  await page.locator('.clipline__dlask-burn').click();
  await within(slow.seen, 'GET of the burn run', state);
  // Уход со страницы истории тем же переходом, что в шапке.
  await page.evaluate(() => { history.pushState(null, '', '/'); dispatchEvent(new PopStateEvent('popstate')); });
  await page.locator('#react-run-shell').waitFor({ timeout: 10_000 });
  const before = state.seen.length;
  slow.release();
  await page.waitForTimeout(500);
  const after = state.seen.slice(before).filter(request => request.method !== 'GET');
  assert.deepEqual(after.concat(state.unexpected.filter(item => !item.startsWith('GET '))), [],
    'the history page that was left must not burn or download');
  assert.equal(await page.locator('#clipStage').evaluate(dialog => dialog.open).catch(() => false), false);
  assert.deepEqual(state.errors, []);
});

browserTest('the same clip opens from history with its server file after leaving the main page', async (page, base) => {
  const runId = 'hist-same-clip';
  const reply = jobReply(runId, 'Fresh history clip');
  const running = structuredClone(reply);
  running.status = 'running';
  running.progress.percent = 72;
  let currentReply = running;
  let resumeOnHome = false;
  const activeJob = JSON.parse(JSON.stringify(fixture('GET /api/jobs/active', 'running').response.body)
    .replaceAll('<uuid:1>', runId).replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  const state = await mockHome(page, base, {
    'POST /api/jobs': { status: 202, body: { job_id: runId } },
    [`GET /api/jobs/${runId}`]: () => ({ status: 200, body: currentReply }),
    'GET /api/jobs/active': () => ({ status: 200,
      body: resumeOnHome ? activeJob : fixture('GET /api/jobs/active', 'none').response.body }),
    'GET /api/runs': { status: 200, body: { runs: [historyRun(runId, 'History clip')], total: 1, active: null } },
    'GET /api/account/storage': { status: 200, body: { outputBytes: 0, cacheBytes: 0, freeBytes: 0 } },
    'GET /api/auth/legal': { status: 200, body: { published: false } },
  });
  await page.route('**/old-live.mp4', route => route.fulfill({ status: 200,
    contentType: 'video/mp4', body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
  await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
    body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
  await startRun(page, base, state, { url: 'https://www.twitch.tv/example/clip/TestClip',
    looks: [['resolution', '720p'], ['vertical', 'off']] });
  await page.locator('#clipsList .clip[data-server-key="uid-c1"]').waitFor({ state: 'attached' });
  await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
  const homeCard = page.locator('#clipStage .clip:not([hidden])');
  await homeCard.locator('.clip__title-input').fill('Local snapshot title');
  await homeCard.locator('.clip__player').evaluate(video => {
    // Synthetic position: the fixture response does not support byte-range seeking.
    Object.defineProperty(video, 'currentTime', { configurable: true, writable: true, value: 3 });
    video.dataset.snapshotVideo = 'same';
  });
  currentReply = structuredClone(reply);
  currentReply.clips[0].duration_s = 21;
  await page.evaluate(async () => {
    const { runStore } = await import('/src/features/run/runStore.ts');
    await runStore.tick();
  });
  const afterSnapshot = await homeCard.evaluate(card => ({
    title: card.querySelector('.clip__title-input').value,
    duration: card.querySelector('.clip__music')?.dataset.duration,
    time: Math.round(card.querySelector('.clip__player').currentTime),
    videoKept: card.querySelector('.clip__player').dataset.snapshotVideo === 'same',
  }));
  assert.equal(afterSnapshot.title, 'Local snapshot title');
  assert.equal(afterSnapshot.duration, '21');
  assert.equal(afterSnapshot.time, 3);
  assert.equal(afterSnapshot.videoKept, true);
  await page.locator('#clipStageClose').click();
  await page.evaluate(async () => {
    const key = document.querySelector('#clipsList .clip[data-server-key="uid-c1"]').dataset.clipKey;
    const { clipMediaStore } = await import('/src/features/clip-editor/clipMediaStore.ts');
    const { footageCanvasStore } = await import('/src/features/clip-editor/footageCanvasStore.ts');
    clipMediaStore.set(key, '/old-live.mp4', 'old-live', false);
    footageCanvasStore.set(key, true);
  });
  await page.locator('a[href="/history"]').click();
  await page.locator('.prof__cliptoggle').first().waitFor();
  await page.evaluate(() => {
    const retired = document.createElement('video');
    retired.dataset.fileId = 'retired-media';
    document.body.append(retired);
    retired.dispatchEvent(new Event('error'));
    retired.remove();
  });
  await page.waitForTimeout(150);
  assert.equal(state.seen.filter(request => request.path === '/api/clips/retired-media/url').length, 0,
    'the editor on the page we left must release its media error listener');
  await page.locator('.prof__cliptoggle').first().click();
  await page.locator('.clipline').getByRole('button', { name: 'Редактировать' }).click();
  const card = page.locator('#clipStage .clip:not([hidden])');
  await card.locator('.clip__player').waitFor();
  assert.equal(new URL(await card.locator('.clip__player').getAttribute('src'), base).pathname,
    new URL(reply.clips[0].url, base).pathname);
  assert.equal(await card.locator('.clip__preview-box').evaluate(box => box.classList.contains('has-footage')), false);
  const recorded = { afterSnapshot, historyTitle: await card.locator('.clip__title-input').inputValue(),
    historyFile: new URL(await card.locator('.clip__player').getAttribute('src'), base).pathname };
  assert.equal(recorded.historyTitle, 'Fresh history clip');
  assert.equal(recorded.historyFile, new URL(reply.clips[0].url, base).pathname);
  await page.locator('#clipStageClose').click();
  currentReply = running;
  resumeOnHome = true;
  // Duplicate polling is an extra timer, so the timers of the resumed run must
  // be created under the test clock: install it before the run is resumed.
  await page.clock.install();
  await page.evaluate(async () => {
    const { runStore } = await import('/src/features/run/runStore.ts');
    await runStore.discover();
  });
  await page.locator('a[href="/"]').first().click();
  await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '72%');
  await page.clock.pauseAt(Date.now() + 60_000);
  if (process.env.SNAPSHOT_EXTRA_POLLER) await page.evaluate(id => {
    // Control: a second poller must turn this scenario red.
    setInterval(() => { void fetch(`/api/jobs/${id}`) }, 1200);
  }, runId);
  const jobGets = () => state.seen.filter(request => request.path === `/api/jobs/${runId}`).length;
  const settle = () => new Promise(resolve => setTimeout(resolve, 400));
  await settle();
  const polls = [];
  for (let i = 0; i < 3; i++) {
    const before = jobGets();
    await page.clock.runFor(1200);
    await settle();
    polls.push(jobGets() - before);
  }
  assert.deepEqual(polls, [1, 1, 1], 'one poll interval after history must issue exactly one job GET');
  recorded.pollsAfterReturn = polls;
  if (process.env.DUMP_RUN_SNAPSHOT) fs.writeFileSync(process.env.DUMP_RUN_SNAPSHOT,
    JSON.stringify(recorded, null, 2) + '\n');
  assert.deepEqual(state.errors, []);
  assert.deepEqual(state.unexpected, []);
});

browserTest('one history click selects its clip; reopening the run retains color until another run opens', async (page, base) => {
  const runA = historyRun('hist-color-a', 'Second moment');
  runA.clips[0].candidateId = 'c2';
  const answerA = jobReply('hist-color-a', 'First moment');
  answerA.clips.push({ ...answerA.clips[0], candidate_id: 'c2', uid: 'uid-c2',
    title: 'Second moment', url: '/files/hist-color-a/second.mp4' });
  const answerB = jobReply('hist-color-b', 'Other run');
  const state = await openHistory(page, base, [runA, historyRun('hist-color-b', 'Other run')], {
    'GET /api/jobs/hist-color-a': { status: 200, body: answerA },
    'GET /api/jobs/hist-color-b': { status: 200, body: answerB },
    'GET /api/title-style': { status: 200, body: {
      profiles: { tiktok_classic: { size: 1, duration: 2.5, mode: 'intro' } },
      bounds: {}, base_size: { tiktok_classic: 108 },
      color_grade: { defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }, bounds: {} },
    } },
  });
  const edit = title => page.locator('.clipline').filter({ hasText: title })
    .getByRole('button', { name: 'Редактировать' });
  const brightness = page.locator('#clipStage .clip:not([hidden]) [data-grade="brightness"]');
  const close = () => page.locator('#clipStageClose').click();
  await edit('Second moment').click();
  await page.locator('#clipStage .clip:not([hidden]) .clip__title-input').waitFor();
  assert.equal(await page.locator('#clipStage .clip:not([hidden]) .clip__title-input').inputValue(), 'Second moment');
  assert.equal(await page.locator('#clipStageCount').textContent(), '2 из 2');
  await page.evaluate(() => window.setLanguage('en'));
  await page.waitForFunction(() => document.querySelector('#clipStageCount')?.textContent === '2 of 2');
  await page.evaluate(() => window.setLanguage('ru'));
  await page.waitForFunction(() => document.querySelector('#clipStageCount')?.textContent === '2 из 2');
  await page.locator('#clipStage .clip:not([hidden]) .clip__tab[data-tab="color"]').click();
  await brightness.fill('0.2');
  await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) [data-grade="brightness"]')?.value === '0.2');
  await close();
  await edit('Second moment').click();
  assert.equal(await brightness.inputValue(), '0.2', 'same run retains its local color edit');
  await close();
  await edit('Other run').click();
  assert.equal(await brightness.inputValue(), '0');
  await close();
  await edit('Second moment').click();
  assert.equal(await brightness.inputValue(), '0', 'another run clears the old run color edit');
  assert.deepEqual(state.errors, []);
  assert.deepEqual(state.unexpected, []);
});
