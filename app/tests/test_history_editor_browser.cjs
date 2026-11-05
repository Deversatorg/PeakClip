// Этап 5, порция 5.2: один вход в редактор из истории (editorHost).
// M03 целиком: побеждает последний клик того же аккаунта, а уход со страницы
// во время открытия ничего не делает от имени ушедшей страницы.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome } = require('../../frontend/tools/browser/harness.cjs');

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
