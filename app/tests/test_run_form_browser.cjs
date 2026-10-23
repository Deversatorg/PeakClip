// Е0. Обязательный в выделенном CI-шаге; обычные Node-тесты могут идти без браузера.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { playwrightModule, startSite, fixture, mockHome, homeReady } = require('../../frontend/tools/browser/harness.cjs');

// These three requests were accepted by the M backend. Legacy keeps its older
// pool and Kick method defaults; every other field must match the fixture.
function expectedLaunchBody(form, { platform, mode, url }) {
  const scenario = mode === 'clip' ? 'clip_ok'
    : platform === 'kick' ? 'kick_highlights_ok' : 'youtube_sequential_ok';
  const expected = { ...fixture('POST /api/jobs', scenario).request.body, url };
  if (form === 'legacy') {
    expected.candidate_count = 20;
    if (platform === 'kick') expected.reranker = 'off';
  }
  delete expected.audio_language;
  return expected;
}

for (const mode of ['legacy', 'react']) {
  test(`общий сценарий: ${mode} запускает Twitch Clip и показывает результат`, { timeout: 60_000 }, async t => {
    const playwright = playwrightModule();
    if (!playwright) { t.skip('Playwright не установлен'); return; }
    const site = await startSite();
    let browser;
    try {
      browser = await playwright.chromium.launch({ headless: true });
      const page = await browser.newPage({ serviceWorkers: 'block' });
      const materialize = record => ({ status: record.response.status,
        body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
          .replaceAll('<uuid:2>', 'run-browser').replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
      const replies = ['queued', 'running', 'done']
        .map(name => materialize(fixture('GET /api/jobs/{job_id}', name)));
      let body = null;
      let reads = 0;
      const state = await mockHome(page, site.base, {
        'POST /api/jobs': request => {
          body = request.postDataJSON();
          return { status: 202, body: { job_id: 'job-browser' } };
        },
        'GET /api/jobs/job-browser': () => replies[Math.min(reads++, replies.length - 1)],
      });
      await page.goto(`${site.base}/?runForm=${mode}`, { waitUntil: 'domcontentloaded' });
      if (mode === 'legacy') await homeReady(page, state);
      await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
      await page.locator('input[name="mode"][value="clip"]').check({ force: true });
      await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
      for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
        await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
      }
      await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
      await page.locator('#startBtn').click();
      try {
        await page.waitForFunction(form => form === 'legacy'
          ? document.querySelector('#stagePct')?.textContent === '100%'
          : document.querySelector('#status-section .stage-name')?.getAttribute('data-status') === 'done',
        mode, { timeout: 10_000 });
      } catch (error) {
        throw new Error(`shared run did not finish: ${JSON.stringify({ mode, body, reads,
          seen: state.seen, errors: state.errors, unexpected: state.unexpected,
          startError: await page.locator('#startError').count()
            ? await page.locator('#startError').textContent() : null,
          stage: await page.locator('#status-section').count()
            ? await page.locator('#status-section').textContent() : null })}`, { cause: error });
      }
      await page.waitForFunction(() => /клип c1/i.test(document.querySelector('#clipsList')?.textContent || ''));
      assert.equal(body.url, 'https://www.twitch.tv/example/clip/TestClip');
      assert.deepEqual(body, expectedLaunchBody(mode, {
        platform: 'twitch', mode: 'clip', url: 'https://www.twitch.tv/example/clip/TestClip',
      }));
      assert.equal(body.platform, 'twitch');
      assert.equal(body.mode, 'clip');
      assert.equal(state.seen.filter(r => r.method === 'POST' && r.path === '/api/jobs').length, 1);
      assert.deepEqual(state.errors, []);
      assert.deepEqual(state.unexpected, []);
    } finally {
      await browser?.close();
      await site.close();
    }
  });
}

test('некорректный сохранённый флаг не включает React-форму, default возвращает старую', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    await page.addInitScript(() => {
      if (!sessionStorage.getItem('run-form-seeded')) {
        localStorage.setItem('peakclip:run-form', 'broken');
        sessionStorage.setItem('run-form-seeded', '1');
      }
    });
    const state = await mockHome(page, site.base);
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    assert.equal(await page.locator('#react-run-shell').count(), 0);
    assert.equal(await page.evaluate(() => typeof window.startJob), 'function');
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('#react-run-shell').waitFor();
    assert.equal(await page.evaluate(() => localStorage.getItem('peakclip:run-form')), 'react');
    await page.goto(`${site.base}/?runForm=default`, { waitUntil: 'domcontentloaded' });
    await page.locator('#form-section').waitFor();
    assert.equal(await page.evaluate(() => localStorage.getItem('peakclip:run-form')), null);
    assert.equal(await page.locator('#react-run-shell').count(), 0);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('переключатель React монтирует один каркас без старых обработчиков формы', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const state = await mockHome(page, site.base);
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('#react-run-shell').waitFor();
    assert.equal(await page.locator('#form-section').count(), 0);
    assert.equal(await page.locator('#clipStage').count(), 1);
    assert.equal(await page.locator('#clipsList').count(), 1);
    assert.equal(await page.evaluate(() => typeof window.startJob), 'undefined');
    assert.equal(await page.evaluate(() => typeof window.applyBurnResult), 'function');
    await page.locator('.lever__key[data-src="youtube"]').click();
    assert.equal(await page.locator('body').getAttribute('data-src'), 'youtube');
    const oldFormReads = state.seen.filter(r => ['/api/lore/status', '/api/youtube/info'].includes(r.path));
    assert.deepEqual(oldFormReads, []);
    await page.waitForFunction(() => document.querySelector('input[name="platform"][value="youtube"]')?.checked);
    await page.locator('#url').fill('https://www.youtube.com/watch?v=dQw4w9WgXcQ');
    await page.locator('#sourcePreviewTitle').waitFor();
    assert.equal(await page.locator('#sourcePreviewTitle').textContent(), 'Тестовая запись');
    assert.equal(state.seen.filter(r => r.path === '/api/youtube/info').length, 1);
    await page.locator('input[name="mode"][value="sequential"]').check({ force: true });
    await page.locator('#seqStartText').fill('01:23');
    await page.locator('#seqStartText').blur();
    assert.equal(await page.locator('#seqTimelineBlock').count(), 1, JSON.stringify(state.errors));
    assert.equal(await page.locator('#seqMarker').getAttribute('aria-valuenow'), '83');
    await page.evaluate(() => window.setLanguage('en'));
    assert.equal(await page.locator('#url').inputValue(), 'https://www.youtube.com/watch?v=dQw4w9WgXcQ');
    assert.equal(await page.locator('#react-run-shell label[for="url"]').innerText(), 'YouTube Video URL');
    assert.equal(await page.locator('#url').getAttribute('placeholder'), 'https://www.youtube.com/watch?v=...');
    assert.equal(await page.locator('#react-run-shell [data-i18n]').count(), 0);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await page.locator('#form-section').waitFor();
    assert.equal(await page.locator('#react-run-shell').count(), 0);
    assert.equal(await page.locator('#clipStage').count(), 1);
    assert.equal(await page.evaluate(() => typeof window.startJob), 'function');
    assert.equal(await page.evaluate(() => localStorage.getItem('peakclip:run-form')), 'legacy');
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('React-форма запускает один прогон и показывает клипы из эталонного ответа', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const running = fixture('GET /api/jobs/{job_id}', 'running').response.body;
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    let polls = 0;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'react-job-1' } },
      'GET /api/jobs/react-job-1': () => ({ status: 200, body: ++polls === 1 ? running : done }),
    });
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('#react-run-shell').waitFor();
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    await page.locator('input[name="resolution"][value="720p"]').check({ force: true });
    await page.locator('#startBtn').waitFor({ state: 'visible' });
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.evaluate(() => { document.querySelector('#startBtn').click(); document.querySelector('#startBtn').click(); });
    await page.locator('#status-section').waitFor();
    await page.waitForFunction(() => document.querySelector('#status-section')?.textContent.includes('Готово'));
    assert.equal(state.seen.filter(r => r.method === 'POST' && r.path === '/api/jobs').length, 1);
    await page.waitForFunction(() => /клип c1/i.test(document.querySelector('#clipsList')?.textContent || ''));
    const clipsText = await page.locator('#clipsList').textContent();
    assert.match(clipsText, /клип c1/i, JSON.stringify({ errors: state.errors, unexpected: state.unexpected }));
    assert.equal(await page.locator('#tabPeaks').isVisible(), true);
    assert.ok(await page.locator('#momentsTrack .peakpin').count() > 0);
    await page.locator('#tabPeaks').click();
    assert.equal(await page.locator('#panePeaks').isVisible(), true);
    await page.locator('#status-section .reveal__tab').click();
    assert.match(await page.locator('#log').textContent(), /./);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('React-форма после 409 открывает активное задание без повторного POST', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    let activeReads = 0;
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': () => ++activeReads === 1
        ? fixture('GET /api/jobs/active', 'none').response
        : materialize(fixture('GET /api/jobs/active', 'running')),
      'POST /api/jobs': materialize(fixture('POST /api/jobs', 'already_running')),
      'GET /api/jobs/job-browser': materialize(fixture('GET /api/jobs/{job_id}', 'running')),
    });
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    await page.locator('input[name="resolution"][value="720p"]').check({ force: true });
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('.run-note')?.dataset.kind === 'conflict');
    assert.equal(state.seen.filter(r => r.method === 'POST' && r.path === '/api/jobs').length, 1);
    assert.ok(activeReads >= 2);
    assert.equal(await page.locator('#startError').count(), 0);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('React-форма находит принятое задание после потерянного сетевого ответа', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    let accepted = false;
    let posts = 0;
    let key = null;
    let activeReads = 0;
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': () => {
        activeReads++;
        return accepted ? materialize(fixture('GET /api/jobs/active', 'running'))
          : fixture('GET /api/jobs/active', 'none').response;
      },
      'POST /api/jobs': request => {
        posts++;
        key = request.headers()['idempotency-key'];
        accepted = true;
        return { abort: 'failed' };
      },
      'GET /api/jobs/job-browser': materialize(fixture('GET /api/jobs/{job_id}', 'running')),
    });
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    await page.locator('input[name="resolution"][value="720p"]').check({ force: true });
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#status-section .stage-name')
      ?.getAttribute('data-status') === 'running');
    assert.equal(posts, 1);
    assert.match(key, /^[0-9a-f-]{36}$/i);
    assert.ok(activeReads >= 2);
    assert.equal(await page.locator('#startError').count(), 0);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('React-форма после 402, 403 и 422 показывает отказ и разрешает исправить запуск', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const refusals = ['quota_exhausted', 'email_not_verified', 'invalid_body']
      .map(name => fixture('POST /api/jobs', name).response);
    const messages = [/лимит|минут|квот/i, /подтверд.*почт|почт.*подтверд/i, /ошиб|проверь/i];
    let posts = 0;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': () => refusals[Math.min(posts++, refusals.length - 1)],
    });
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    await page.locator('input[name="resolution"][value="720p"]').check({ force: true });
    for (let attempt = 1; attempt <= 3; attempt++) {
      await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
      const posted = page.waitForResponse(response => new URL(response.url()).pathname === '/api/jobs'
        && response.request().method() === 'POST');
      await page.locator('#startBtn').click();
      await posted;
      await page.waitForFunction(() => document.querySelector('#startError')?.textContent?.trim()
        && !document.querySelector('#startBtn')?.disabled);
      assert.equal(posts, attempt);
      assert.match(await page.locator('#startError').textContent(), messages[attempt - 1]);
      if (attempt === 2) assert.equal(await page.locator('#startError .resend__btn').count(), 1);
    }
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('React-форма восстанавливает запуск после сбоя health без перезагрузки', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const healthy = fixture('GET /api/health', 'pilot_ready', 'p').response;
    const pilotPaused = fixture('GET /api/health', 'pilot_paused', 'p').response;
    let healthReads = 0;
    const state = await mockHome(page, site.base, {
      'GET /api/health': () => {
        healthReads++;
        if (healthReads === 1) return { status: 503, body: { detail: 'unavailable' } };
        if (healthReads === 2) return pilotPaused;
        return healthy;
      },
    });
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.waitForFunction(() => document.querySelector('#startBtn')?.disabled === true);
    assert.equal(healthReads, 1);
    const paused = page.waitForResponse(response => new URL(response.url()).pathname === '/api/health');
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await paused;
    assert.equal(healthReads, 2);
    assert.equal(await page.locator('#startBtn').isDisabled(), true);
    const recovered = page.waitForResponse(response => new URL(response.url()).pathname === '/api/health');
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await recovered;
    await page.waitForFunction(() => document.querySelector('#startBtn')?.disabled === false);
    assert.equal(healthReads, 3);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('React-форма объясняет production-отказы запуска и Retry-After', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const refusals = [
      fixture('POST /api/jobs', 'rate_limited', 'p').response,
      fixture('POST /api/jobs', 'queue_full', 'p').response,
      fixture('POST /api/jobs', 'disk_space_low', 'p').response,
      fixture('POST /api/jobs', 'storage_exhausted', 'p').response,
      fixture('POST /api/jobs', 'pilot_paused', 'p').response,
    ];
    const messages = [/60/, /очередь/i, /места для обработки/i,
      /места для новых клипов/i, /приостановлен/i];
    let posts = 0;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': () => refusals[Math.min(posts++, refusals.length - 1)],
    });
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    await page.locator('input[name="resolution"][value="720p"]').check({ force: true });
    for (let attempt = 1; attempt <= refusals.length; attempt++) {
      await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
      const posted = page.waitForResponse(response => new URL(response.url()).pathname === '/api/jobs'
        && response.request().method() === 'POST');
      await page.locator('#startBtn').click();
      await posted;
      await page.waitForFunction(() => document.querySelector('#startError')?.textContent?.trim()
        && !document.querySelector('#startBtn')?.disabled);
      assert.equal(posts, attempt);
      assert.match(await page.locator('#startError').textContent(), messages[attempt - 1]);
    }
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('React-форма оставляет отмену доступной после отказа и ждёт статус сервера', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const running = materialize(fixture('GET /api/jobs/{job_id}', 'running'));
    const cancelled = materialize(fixture('GET /api/jobs/{job_id}', 'cancelled'));
    cancelled.body.clips = running.body.clips;
    let attempts = 0;
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': materialize(fixture('GET /api/jobs/active', 'running')),
      'GET /api/jobs/job-browser': () => attempts < 2 ? running : cancelled,
      'POST /api/jobs/job-browser/cancel': () => ++attempts === 1
        ? { status: 500, body: { detail: 'temporary' } }
        : materialize(fixture('POST /api/jobs/{job_id}/cancel', 'ok_running')),
    });
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('#status-section [data-status="running"]').waitFor();
    const cancel = page.locator('#status-section').getByRole('button', { name: 'Остановить' });
    await cancel.click();
    await page.waitForFunction(() => document.querySelector('#status-section .run-error')?.textContent.includes('Остановить не получилось'));
    assert.equal(await cancel.isEnabled(), true);
    await cancel.click();
    await page.locator('#status-section [data-status="cancelled"]').waitFor();
    assert.equal(attempts, 2);
    assert.match(await page.locator('#clipsList').textContent(), /клип c1/i);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('React-форма отбрасывает ответ прежнего аккаунта', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const authA = fixture('GET /api/auth/me', 'owner').response;
    const authB = { ...authA, body: { ...authA.body, email: 'b@example.com' } };
    const activeRecord = fixture('GET /api/jobs/active', 'running').response;
    const stateRecord = fixture('GET /api/jobs/{job_id}', 'running').response;
    const forJob = (record, id) => ({ status: record.status,
      body: JSON.parse(JSON.stringify(record.body).replaceAll('<uuid:1>', id)
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const stateB = forJob(stateRecord, 'job-B');
    stateB.body.progress.percent = 39;
    stateB.body.log_lines = ['прогон B'];
    let account = 'A';
    let oldReads = 0;
    const state = await mockHome(page, site.base, {
      'GET /api/auth/me': () => account === 'A' ? authA : authB,
      'GET /api/jobs/active': () => forJob(activeRecord, `job-${account}`),
      'GET /api/jobs/job-A': async () => {
        oldReads++;
        await new Promise(resolve => setTimeout(resolve, 1500));
        return forJob(stateRecord, 'job-A');
      },
      'GET /api/jobs/job-B': stateB,
    });
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('#status-section').waitFor();
    const untilOldStarts = Date.now() + 4000;
    while (!oldReads && Date.now() < untilOldStarts) await new Promise(resolve => setTimeout(resolve, 20));
    assert.equal(oldReads, 1);
    account = 'B';
    await page.evaluate(async () => { await (await import('/src/useAccount.js')).refreshAccount(); });
    await page.waitForFunction(() => document.querySelector('#status-section [role="progressbar"]')?.getAttribute('aria-valuenow') === '39');
    await new Promise(resolve => setTimeout(resolve, 1700));
    assert.equal(await page.locator('#status-section [role="progressbar"]').getAttribute('aria-valuenow'), '39');
    await page.locator('#status-section .reveal__tab').click();
    assert.match(await page.locator('#log').textContent(), /прогон B/);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('React-форма переживает сеть и 401, затем останавливается на 404', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    await page.addInitScript(() => {
      window.__needAccountCount = 0;
      window.addEventListener('peakclip:need-account', () => { window.__needAccountCount++; });
    });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    let reads = 0;
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': materialize(fixture('GET /api/jobs/active', 'running')),
      'GET /api/jobs/job-browser': () => {
        reads++;
        if (reads <= 3) return { status: 503, body: { detail: 'offline' } };
        if (reads === 4) return materialize(fixture('GET /api/jobs/{job_id}', 'running'));
        if (reads <= 6) return materialize(fixture('GET /api/jobs/{job_id}', 'unauthorized'));
        return materialize(fixture('GET /api/jobs/{job_id}', 'not_found'));
      },
    });
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => document.querySelector('#status-section')?.textContent.includes('Нет связи с сервером'));
    await page.waitForFunction(() => document.querySelector('#status-section [role="progressbar"]')?.getAttribute('aria-valuenow') === '72');
    await page.waitForFunction(() => window.__needAccountCount === 1);
    await page.waitForFunction(() => document.querySelector('#status-section')?.textContent.includes('Задача больше не найдена'));
    const completedReads = reads;
    await new Promise(resolve => setTimeout(resolve, 1500));
    assert.equal(reads, completedReads);
    assert.equal(await page.evaluate(() => window.__needAccountCount), 1);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('React-форма после ответа без job_id повторяет тот же ключ запуска', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const keys = [];
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': request => {
        keys.push(request.headers()['idempotency-key']);
        return keys.length === 1 ? { status: 202, body: {} }
          : { status: 202, body: { job_id: 'react-retry-job' } };
      },
      'GET /api/jobs/react-retry-job': fixture('GET /api/jobs/{job_id}', 'running').response,
    });
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    await page.locator('input[name="resolution"][value="720p"]').check({ force: true });
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.locator('#startError').waitFor();
    assert.match(await page.locator('#startError').textContent(), /мог принять задание/i);
    assert.equal(keys.length, 1);
    await page.locator('#startBtn').click();
    await page.locator('#status-section').waitFor();
    assert.equal(keys.length, 2);
    assert.ok(keys[0]);
    assert.equal(keys[0], keys[1]);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('React-форма держит publishing активным и показывает частичный итог', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<uuid:2>', 'run-browser').replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const active = materialize(fixture('GET /api/jobs/active', 'running'));
    const publishing = materialize(fixture('GET /api/jobs/{job_id}', 'running'));
    const partial = materialize(fixture('GET /api/jobs/{job_id}', 'done'));
    active.body.job.status = 'publishing';
    publishing.body.status = 'publishing';
    publishing.body.job.status = 'publishing';
    partial.body.run_status = 'partial';
    let phase = 'publishing';
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': active,
      'GET /api/jobs/job-browser': () => phase === 'publishing' ? publishing : partial,
    });
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('#status-section [data-status="publishing"]').waitFor();
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    assert.equal(await page.locator('#startBtn').isDisabled(), true);
    assert.equal(await page.locator('.topnav__link.is-live').count(), 1);
    phase = 'done';
    await page.locator('#status-section [data-status="done"]').waitFor();
    await page.waitForFunction(() => document.querySelector('#banner')?.textContent.includes('Часть клипов'));
    assert.equal(await page.locator('.topnav__link.is-live').count(), 0);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('переключение legacy → React → legacy сохраняет активный прогон', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': materialize(fixture('GET /api/jobs/active', 'running')),
      'GET /api/jobs/job-browser': materialize(fixture('GET /api/jobs/{job_id}', 'running')),
    });
    for (const form of ['legacy', 'react', 'legacy']) {
      await page.goto(`${site.base}/?runForm=${form}`, { waitUntil: 'domcontentloaded' });
      await page.waitForFunction(() => document.querySelector('#status-section')?.classList.contains('is-live'));
      assert.equal(await page.locator('#clipStage').count(), 1);
      assert.equal(await page.locator('#form-section').count(), form === 'legacy' ? 1 : 0);
      assert.equal(await page.locator('#react-run-shell').count(), form === 'react' ? 1 : 0);
      assert.equal(await page.locator('.topnav__link.is-live').count(), 1);
    }
    assert.ok(state.seen.filter(r => r.path === '/api/jobs/job-browser').length >= 3);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('карточки React-формы занимают две колонки на широком экране и одну на узком', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const state = await mockHome(page, site.base);
    await page.goto(`${site.base}/?runForm=react`, { waitUntil: 'domcontentloaded' });
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    assert.equal(await page.locator('#whatCard #modeContainer').count(), 1);
    const positions = () => page.evaluate(() => {
      const box = id => document.getElementById(id).getBoundingClientRect();
      return { what: box('whatCard').toJSON(), where: box('whereCard').toJSON(),
        method: box('methodCard').toJSON(), looks: box('looksCard').toJSON() };
    });
    const wide = await positions();
    assert.ok(Math.abs(wide.what.top - wide.where.top) < 2);
    assert.ok(wide.where.left > wide.what.right);
    assert.ok(wide.method.top >= wide.what.bottom);
    assert.ok(wide.looks.top >= wide.method.bottom);
    await page.setViewportSize({ width: 390, height: 844 });
    const narrow = await positions();
    assert.ok(narrow.where.top >= narrow.what.bottom);
    assert.ok(narrow.method.top >= narrow.where.bottom);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('главная и предпросмотр источника работают с API из эталонов', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const state = await mockHome(page, site.base);
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('label').filter({ has: page.locator('input[name="platform"][value="youtube"]') }).click();
    const url = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ';
    const preview = page.waitForResponse(r => new URL(r.url()).pathname === '/api/youtube/info');
    await page.locator('#url').fill(url);
    await preview;
    await page.waitForFunction(() => !document.querySelector('#quotaLine').hidden);
    assert.equal(await page.locator('#url').inputValue(), url);
    assert.ok(state.seen.some(r => r.path === '/api/youtube/info' && r.query.url === url));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('после перезагрузки форма и шапка восстанавливают один идущий прогон', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const active = materialize(fixture('GET /api/jobs/active', 'running'));
    const running = materialize(fixture('GET /api/jobs/{job_id}', 'running'));
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': active,
      'GET /api/jobs/job-browser': running,
    });
    for (let load = 0; load < 2; load++) {
      await page.goto(site.base, { waitUntil: 'domcontentloaded' });
      await homeReady(page, state);
      await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '72%');
      assert.equal(await page.locator('#status-section').isVisible(), true);
      assert.equal(await page.locator('#cancelBtn').isVisible(), true);
      assert.equal(await page.locator('.topnav__link.is-live').count(), 1);
      assert.match(await page.locator('#log').textContent(), /Клип 1 из 3: готов/);
    }
    const activeReads = state.seen.filter(r => r.path === '/api/jobs/active');
    assert.ok(activeReads.length <= 2, `два экрана сделали лишний поиск: ${activeReads.length}`);
    assert.ok(state.seen.some(r => r.path === '/api/jobs/job-browser' && r.query.log_from === '0'));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('опрос переживает сбои и 401, а 404 завершает наблюдение', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    await page.addInitScript(() => {
      window.__needAccountCount = 0;
      window.addEventListener('peakclip:need-account', () => { window.__needAccountCount++; });
    });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const active = materialize(fixture('GET /api/jobs/active', 'running'));
    const running = materialize(fixture('GET /api/jobs/{job_id}', 'running'));
    const unauthorized = materialize(fixture('GET /api/jobs/{job_id}', 'unauthorized'));
    const missing = materialize(fixture('GET /api/jobs/{job_id}', 'not_found'));
    let reads = 0;
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': active,
      'GET /api/jobs/job-browser': () => {
        reads++;
        if (reads <= 3) return { status: 503, body: { detail: 'offline' } };
        if (reads === 4) return running;
        if (reads <= 6) return unauthorized;
        return missing;
      },
    });
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.waitForFunction(() => document.querySelector('#stageDetail')?.textContent?.includes('Нет связи'));
    assert.equal(await page.locator('#stagePct').textContent(), '—');
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '72%');
    await page.waitForFunction(() => window.__needAccountCount === 1);
    await page.waitForFunction(() => document.querySelector('#stageDetail')?.textContent?.includes('перезапущен'));
    assert.equal(await page.evaluate(() => window.__needAccountCount), 1);
    assert.equal(reads, 7);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('запуск из формы посылает согласованное тело и показывает готовые клипы', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<uuid:2>', 'run-browser').replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const acceptedFixture = fixture('POST /api/jobs', 'ok');
    const replies = [fixture('GET /api/jobs/{job_id}', 'queued'),
      fixture('GET /api/jobs/{job_id}', 'running'),
      fixture('GET /api/jobs/{job_id}', 'done')].map(materialize);
    let body = null;
    let reads = 0;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': request => { body = request.postDataJSON(); return materialize(acceptedFixture); },
      'GET /api/jobs/job-browser': () => replies[Math.min(reads++, replies.length - 1)],
    });
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('label').filter({ has: page.locator('input[name="platform"][value="twitch"]') }).click();
    await page.locator('#url').fill(acceptedFixture.request.body.url);
    for (const [name, value] of [['resolution', '720p'], ['cutQuality', 'deep'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.locator('#top').fill('3');
    await page.locator('#startBtn').click();
    try {
      await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 8000 });
    } catch (error) {
      throw new Error(`run did not finish: ${JSON.stringify({ body, reads, seen: state.seen,
        errors: state.errors, unexpected: state.unexpected,
        startError: await page.locator('#startError').textContent(),
        stage: await page.locator('#stagePct').textContent() })}`, { cause: error });
    }
    const expected = { ...acceptedFixture.request.body };
    // При выключенном анализе чата пул скрыт и сохраняет исходное 20;
    // API-эталон снят с явно заданным 15. Без нескольких аудиодорожек форма
    // опускает поле, которое в эталоне явно равно null.
    expected.candidate_count = 20;
    delete expected.audio_language;
    assert.deepEqual(body, expected);
    assert.ok(reads >= 3);
    assert.equal(await page.locator('#clips-section').isVisible(), true);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

for (const mode of ['legacy', 'react']) {
  test(`общий сценарий: завершившийся без вкладки прогон ${mode} показывается ровно один раз`, { timeout: 60_000 }, async t => {
    const playwright = playwrightModule();
    if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
    const site = await startSite();
    let browser;
    try {
      browser = await playwright.chromium.launch({ headless: true });
      const page = await browser.newPage({ serviceWorkers: 'block' });
      await page.addInitScript(() => {
        let hash = 5381;
        for (const ch of '<redacted>') hash = ((hash * 33) ^ ch.codePointAt(0)) >>> 0;
        if (!sessionStorage.getItem('finished-seeded')) {
          localStorage.setItem('peakclip:watchRun', JSON.stringify({ job: 'job-browser', owner: hash.toString(36) }));
          sessionStorage.setItem('finished-seeded', '1');
        }
      });
      const doneRecord = fixture('GET /api/jobs/{job_id}', 'done');
      const done = { status: doneRecord.response.status,
        body: JSON.parse(JSON.stringify(doneRecord.response.body).replaceAll('<uuid:1>', 'job-browser')
          .replaceAll('<uuid:2>', 'run-browser').replaceAll('<ts>', '2026-10-21T19:00:00Z')) };
      const state = await mockHome(page, site.base, { 'GET /api/jobs/job-browser': done });
      await page.goto(`${site.base}/?runForm=${mode}`, { waitUntil: 'domcontentloaded' });
      if (mode === 'legacy') await homeReady(page, state);
      await page.waitForFunction(form => form === 'legacy'
        ? document.querySelector('#stagePct')?.textContent === '100%'
        : document.querySelector('#status-section .stage-name')?.getAttribute('data-status') === 'done', mode);
      assert.equal(await page.locator('#clips-section').isVisible(), true);
      assert.equal(await page.evaluate(() => localStorage.getItem('peakclip:watchRun')), null);
      const firstReads = state.seen.filter(r => r.path === '/api/jobs/job-browser').length;
      assert.equal(firstReads, 1);
      await page.reload({ waitUntil: 'domcontentloaded' });
      if (mode === 'legacy') await homeReady(page, state);
      assert.equal(await page.locator('#status-section').isVisible(), false);
      assert.equal(state.seen.filter(r => r.path === '/api/jobs/job-browser').length, firstReads);
      assert.deepEqual(state.errors, []);
      assert.deepEqual(state.unexpected, []);
    } finally {
      await browser?.close();
      await site.close();
    }
  });
}

test('отказ отмены возвращает кнопку, принятую отмену завершает статус сервера', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const active = materialize(fixture('GET /api/jobs/active', 'running'));
    const running = materialize(fixture('GET /api/jobs/{job_id}', 'running'));
    const cancelled = materialize(fixture('GET /api/jobs/{job_id}', 'cancelled'));
    // В снятом cancelled клипов нет; добавляем уже готовый клип из running,
    // чтобы проверить сохранение частичного результата после отмены.
    cancelled.body.clips = running.body.clips;
    const accepted = materialize(fixture('POST /api/jobs/{job_id}/cancel', 'ok_running'));
    let attempts = 0;
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': active,
      'GET /api/jobs/job-browser': () => attempts < 2 ? running : cancelled,
      'POST /api/jobs/job-browser/cancel': () => ++attempts === 1
        ? { status: 500, body: { detail: 'temporary' } } : accepted,
    });
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '72%');
    await page.locator('#cancelBtn').click();
    await page.waitForFunction(() => document.querySelector('#cancelBtn')?.disabled === false);
    assert.equal(attempts, 1);
    await page.locator('#cancelBtn').click();
    await page.waitForFunction(() => document.querySelector('#stageText')?.textContent?.includes('Отменено'));
    assert.equal(attempts, 2);
    assert.equal(await page.locator('#clips-section').isVisible(), true);
    assert.match(await page.locator('#clipsList').textContent(), /клип c1/i);
    assert.equal(await page.locator('.topnav__link.is-live').count(), 0);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

for (const mode of ['legacy', 'react']) {
  test(`общий сценарий: гость ${mode} видит вход до проверки незаполненной формы`, { timeout: 60_000 }, async t => {
    const playwright = playwrightModule();
    if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
    const site = await startSite();
    let browser;
    try {
      browser = await playwright.chromium.launch({ headless: true });
      const page = await browser.newPage({ serviceWorkers: 'block' });
      const guest = fixture('GET /api/auth/me', 'guest').response;
      const state = await mockHome(page, site.base, { 'GET /api/auth/me': guest });
      await page.goto(`${site.base}/?runForm=${mode}`, { waitUntil: 'domcontentloaded' });
      if (mode === 'legacy') await homeReady(page, state);
      await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
      await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
      await page.locator('#startBtn').click();
      await page.getByRole('dialog').waitFor();
      assert.equal(await page.locator('#startError').isVisible(), false);
      assert.equal(state.seen.filter(r => r.path === '/api/jobs' && r.method === 'POST').length, 0);
      assert.deepEqual(state.errors, []);
      assert.deepEqual(state.unexpected, []);
    } finally {
      await browser?.close();
      await site.close();
    }
  });
}

test('409 при запуске открывает уже идущий прогон', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const running = materialize(fixture('GET /api/jobs/{job_id}', 'running'));
    let activeReads = 0;
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': () => ++activeReads === 1
        ? fixture('GET /api/jobs/active', 'none').response
        : materialize(fixture('GET /api/jobs/active', 'running')),
      'POST /api/jobs': materialize(fixture('POST /api/jobs', 'already_running')),
      'GET /api/jobs/job-browser': running,
    });
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('label').filter({ has: page.locator('input[name="platform"][value="twitch"]') }).click();
    await page.locator('#url').fill('https://www.twitch.tv/videos/2345678901');
    for (const [name, value] of [['resolution', '720p'], ['cutQuality', 'deep'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#runNote')?.dataset.kind === 'conflict');
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '72%');
    assert.ok(activeReads >= 2);
    assert.equal(await page.locator('#startError').isVisible(), false);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('отказы 402, 403 и 422 возвращают форму и показывают причину', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const refusals = ['quota_exhausted', 'email_not_verified', 'invalid_body']
      .map(name => fixture('POST /api/jobs', name).response);
    let posts = 0;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': () => refusals[Math.min(posts++, refusals.length - 1)],
    });
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('label').filter({ has: page.locator('input[name="platform"][value="twitch"]') }).click();
    await page.locator('#url').fill('https://www.twitch.tv/videos/2345678901');
    for (const [name, value] of [['resolution', '720p'], ['cutQuality', 'deep'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    for (let attempt = 1; attempt <= 3; attempt++) {
      const posted = page.waitForResponse(response => new URL(response.url()).pathname === '/api/jobs'
        && response.request().method() === 'POST');
      await page.locator('#startBtn').click();
      await posted;
      await page.waitForFunction(() => document.querySelector('#startError')?.classList.contains('hidden') === false
        && document.querySelector('#startBtn')?.disabled === false);
      assert.equal(posts, attempt);
      assert.ok((await page.locator('#startError').textContent()).trim().length > 0);
      if (attempt === 2) assert.equal(await page.locator('#startError .resend__btn').count(), 1);
    }
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('смена аккаунта отбрасывает поздний ответ прежнего прогона', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const authA = fixture('GET /api/auth/me', 'owner').response;
    const authB = { ...authA, body: { ...authA.body, email: 'b@example.com' } };
    const activeRecord = fixture('GET /api/jobs/active', 'running').response;
    const stateRecord = fixture('GET /api/jobs/{job_id}', 'running').response;
    const forJob = (record, id) => ({ status: record.status,
      body: JSON.parse(JSON.stringify(record.body).replaceAll('<uuid:1>', id)
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const stateB = forJob(stateRecord, 'job-B');
    stateB.body.progress.percent = 39;
    stateB.body.log_lines = ['прогон B'];
    let account = 'A';
    let oldReads = 0;
    const state = await mockHome(page, site.base, {
      'GET /api/auth/me': () => account === 'A' ? authA : authB,
      'GET /api/jobs/active': () => forJob(activeRecord, `job-${account}`),
      'GET /api/jobs/job-A': async () => {
        oldReads++;
        await new Promise(resolve => setTimeout(resolve, 1500));
        return forJob(stateRecord, 'job-A');
      },
      'GET /api/jobs/job-B': stateB,
    });
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.waitForFunction(() => window.startJob && document.querySelector('#status-section')
      && document.querySelector('#runNote')?.dataset.kind === 'resumed');
    const untilOldStarts = Date.now() + 4000;
    while (!oldReads && Date.now() < untilOldStarts) await new Promise(resolve => setTimeout(resolve, 20));
    assert.equal(oldReads, 1);
    account = 'B';
    await page.evaluate(async () => { await (await import('/src/useAccount.js')).refreshAccount(); });
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '39%');
    await new Promise(resolve => setTimeout(resolve, 1700));
    assert.equal(await page.locator('#stagePct').textContent(), '39%');
    assert.match(await page.locator('#log').textContent(), /прогон B/);
    assert.equal(await page.locator('.topnav__link.is-live').count(), 1);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('publishing сохраняет наблюдение и блокировку нового запуска', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const asJob = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<uuid:2>', 'run-browser').replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const active = asJob(fixture('GET /api/jobs/active', 'running'));
    const publishing = asJob(fixture('GET /api/jobs/{job_id}', 'running'));
    const done = asJob(fixture('GET /api/jobs/{job_id}', 'done'));
    // W01 пока без серверного эталона: здесь только состояние клиента.
    active.body.job.status = 'publishing';
    publishing.body.status = 'publishing';
    publishing.body.job.status = 'publishing';
    let phase = 'publishing';
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': active,
      'GET /api/jobs/job-browser': () => phase === 'publishing' ? publishing : done,
    });
    for (let load = 0; load < 2; load++) {
      await page.goto(site.base, { waitUntil: 'domcontentloaded' });
      await homeReady(page, state);
      await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '72%');
      assert.equal(await page.locator('#startBtn').isDisabled(), true);
      assert.equal(await page.locator('.topnav__link.is-live').count(), 1);
    }
    phase = 'done';
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%');
    assert.equal(await page.locator('.topnav__link.is-live').count(), 0);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('частично завершённый прогон объясняет недостающие клипы', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<uuid:2>', 'run-browser').replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const active = materialize(fixture('GET /api/jobs/active', 'running'));
    const partial = materialize(fixture('GET /api/jobs/{job_id}', 'done'));
    // В снятых ответах нет partial; проверяем реакцию клиента на поле контракта.
    partial.body.run_status = 'partial';
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': active,
      'GET /api/jobs/job-browser': partial,
    });
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%');
    assert.match(await page.locator('#banner').textContent(), /Часть клипов/);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('смена языка во время прогона сохраняет ввод и живой статус', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': materialize(fixture('GET /api/jobs/active', 'running')),
      'GET /api/jobs/job-browser': materialize(fixture('GET /api/jobs/{job_id}', 'running')),
    });
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '72%');
    const url = 'https://www.twitch.tv/videos/2345678901';
    await page.locator('label').filter({ has: page.locator('input[name="platform"][value="twitch"]') }).click();
    await page.locator('#url').fill(url);
    await page.evaluate(() => window.setLanguage('en'));
    await page.waitForFunction(() => document.documentElement.lang === 'en');
    assert.equal(await page.locator('#url').inputValue(), url);
    assert.equal(await page.locator('#stagePct').textContent(), '72%');
    assert.equal(await page.locator('#status-section').isVisible(), true);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('общий сценарий: Kick и YouTube запускаются со своей площадкой и режимом', { timeout: 120_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const acceptedRecord = fixture('POST /api/jobs', 'ok').response;
    const materialize = record => ({ status: record.status,
      body: JSON.parse(JSON.stringify(record.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<uuid:2>', 'run-browser').replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    for (const [form, choice] of ['legacy', 'react'].flatMap(form => [
      { platform: 'kick', mode: 'highlights', url: 'https://kick.com/streamer/videos/12345678-1234-1234-1234-123456789abc' },
      { platform: 'youtube', mode: 'sequential', url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ' },
    ].map(choice => [form, choice]))) {
      const page = await browser.newPage({ serviceWorkers: 'block' });
      let body = null;
      let reads = 0;
      const replies = ['queued', 'running', 'done']
        .map(name => materialize(fixture('GET /api/jobs/{job_id}', name).response));
      const state = await mockHome(page, site.base, {
        'POST /api/jobs': request => { body = request.postDataJSON(); return materialize(acceptedRecord); },
        'GET /api/jobs/job-browser': () => replies[Math.min(reads++, replies.length - 1)],
      });
      await page.goto(`${site.base}/?runForm=${form}`, { waitUntil: 'domcontentloaded' });
      if (form === 'legacy') await homeReady(page, state);
      await page.locator(`input[name="platform"][value="${choice.platform}"]`).check({ force: true });
      await page.locator('#url').fill(choice.url);
      if (choice.mode !== 'highlights') {
        await page.locator(`input[name="mode"][value="${choice.mode}"]`).check({ force: true });
      }
      await page.locator('input[name="resolution"][value="720p"]').check({ force: true });
      const quality = page.locator('input[name="cutQuality"][value="deep"]');
      if (await quality.isVisible()) await page.locator('label').filter({ has: quality }).click();
      const format = page.locator('input[name="vertical"][value="off"]');
      if (await format.isVisible()) await page.locator('label').filter({ has: format }).click();
      await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
      await page.locator('#startBtn').click();
      try {
        await page.waitForFunction(form => form === 'legacy'
          ? document.querySelector('#stagePct')?.textContent === '100%'
          : document.querySelector('#status-section .stage-name')?.getAttribute('data-status') === 'done',
        form, { timeout: 10_000 });
      } catch (error) {
        throw new Error(`${form}/${choice.platform}/${choice.mode}: ${JSON.stringify({ body, reads,
          seen: state.seen, errors: state.errors, unexpected: state.unexpected,
          startError: await page.locator('#startError').count()
            ? await page.locator('#startError').textContent() : null,
          stage: await page.locator('#status-section').count()
            ? await page.locator('#status-section').textContent() : null })}`, { cause: error });
      }
      assert.equal(body.platform, choice.platform);
      assert.equal(body.mode, choice.mode);
      assert.equal(body.url, choice.url);
      assert.deepEqual(body, expectedLaunchBody(form, choice));
      assert.deepEqual(state.errors, []);
      assert.deepEqual(state.unexpected, []);
      await page.close();
    }
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('смена языка во время отправки не меняет запрос и итог', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<uuid:2>', 'run-browser').replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    let body = null;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': async request => {
        body = request.postDataJSON();
        await gate;
        return materialize(fixture('POST /api/jobs', 'ok'));
      },
      'GET /api/jobs/job-browser': materialize(fixture('GET /api/jobs/{job_id}', 'done')),
    });
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    const url = 'https://www.twitch.tv/videos/2345678901';
    await page.locator('label').filter({ has: page.locator('input[name="platform"][value="twitch"]') }).click();
    await page.locator('#url').fill(url);
    for (const [name, value] of [['resolution', '720p'], ['cutQuality', 'deep'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    const posted = page.waitForRequest(request => new URL(request.url()).pathname === '/api/jobs'
      && request.method() === 'POST');
    await page.locator('#startBtn').click();
    await posted;
    await page.evaluate(() => window.setLanguage('en'));
    release();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%');
    assert.equal(body.url, url);
    assert.equal(await page.locator('#url').inputValue(), url);
    assert.equal(await page.locator('#status-section').isVisible(), true);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});
