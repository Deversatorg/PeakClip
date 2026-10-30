// Browser regression for the legacy clip-stage dialog and its player cleanup.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, fixture, mockHome, homeReady } = require('../../frontend/tools/browser/harness.cjs');

test('legacy clip editor opens, wraps through clips, pauses on close, and reopens', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'clip-editor-job')
      .replaceAll('<uuid:2>', 'clip-editor-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    reply.clips[0].description = 'Описание <b>клипа</b> & ссылка';
    const ratingRequests = [];
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'clip-editor-job' } },
      'GET /api/jobs/clip-editor-job': { status: 200, body: reply },
      'PUT /api/runs/clip-editor-job/clips/uid-c1/rating': async request => {
        const rating = request.postDataJSON();
        ratingRequests.push(rating);
        return { status: 200, body: { rating } };
      },
    });
    // Keep the browser media element real and playable while all app APIs stay mocked.
    await page.route('**/files/**', route => route.fulfill({
      status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')),
    }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    try {
      await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    } catch (error) {
      throw new Error(`Finished run did not render: ${JSON.stringify({ seen: state.seen, errors: state.errors,
        unexpected: state.unexpected, startError: await page.locator('#startError').textContent().catch(() => null),
        status: await page.locator('#status-section').textContent().catch(() => null) })}`, { cause: error });
    }
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length >= 2);

    const tiles = page.locator('#clipDeck .cliptile');
    assert.ok(await tiles.count() >= 2);
    await tiles.first().click();
    const dialog = page.locator('#clipStage');
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const count = page.locator('#clipStageCount');
    assert.match(await count.textContent(), /1\s*(из|of)\s*3/);
    const mediaBox = await page.locator('#clipStage .clip:not([hidden]) .clip__media').boundingBox();
    const infoBox = await page.locator('#clipStage .clip:not([hidden]) .clip__info').boundingBox();
    assert.ok(mediaBox && infoBox && mediaBox.width > 200 && mediaBox.x < infoBox.x,
      'медиаблок остаётся видимой первой колонкой карточки');
    const firstTitle = page.locator('#clipStage .clip:not([hidden]) .clip__title-input');
    await firstTitle.fill('Название после правки');
    assert.match(await page.locator('#clipStage .clip:not([hidden]) .clip__title-overlay-text').textContent(),
      /НАЗВАНИЕ ПОСЛЕ ПРАВКИ/);
    assert.equal(await tiles.first().locator('.cliptile__name').textContent(), 'Название после правки');
    const description = page.locator('#clipStage .clip:not([hidden]) .clip__desc-text');
    assert.equal(await description.textContent(), 'Описание <b>клипа</b> & ссылка');
    assert.equal(await description.locator('b').count(), 0);
    assert.equal(await page.locator('#clipStage .clip:not([hidden]) .clip__details-list dd').first().textContent(), 'chat');
    await page.locator('#clipStage .clip:not([hidden]) .clip__desc-copy').click();
    await page.waitForFunction(() => /Скопировано|Выделено/.test(
      document.querySelector('#clipStage .clip:not([hidden]) .clip__desc-copy')?.textContent || ''));
    assert.match(await page.locator('#clipStage .clip:not([hidden]) .clip__desc-copy').textContent(),
      /Скопировано|Выделено/);
    await firstTitle.focus();
    await page.keyboard.press('ArrowRight');
    assert.match(await count.textContent(), /1\s*(из|of)\s*3/, 'стрелка в поле правит текст, а не листает клипы');
    const vote = page.locator('#clipStage .clip:not([hidden]) .cvote');
    const firstRatingReply = page.waitForResponse(response => response.url().includes('/api/runs/clip-editor-job/clips/uid-c1/rating')
      && response.request().method() === 'PUT');
    await vote.locator('.cvote__btn[data-grade="0"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .cvote__btn[data-grade="0"]')
      ?.getAttribute('aria-pressed') === 'true');
    await firstRatingReply;
    assert.deepEqual(ratingRequests, [{ grade: 0, reasons: [], note: '' }]);
    const reasonReply = page.waitForResponse(response => response.url().includes('/api/runs/clip-editor-job/clips/uid-c1/rating')
      && response.request().method() === 'PUT');
    await vote.locator('.cvote__tag[data-reason="no_audio"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .cvote__tag[data-reason="no_audio"]')
      ?.getAttribute('aria-pressed') === 'true');
    await reasonReply;
    assert.deepEqual(ratingRequests[1], { grade: 0, reasons: ['no_audio'], note: '' });

    const exportMore = page.locator('#clipStage .clip:not([hidden]) .clip__dl-more');
    await exportMore.click();
    const exportMenu = page.locator('#clipStage .clip:not([hidden]) .clip__dl-menu');
    await exportMenu.waitFor();
    assert.equal(await exportMore.getAttribute('aria-expanded'), 'true');
    await page.keyboard.press('End');
    assert.equal(await page.locator(':focus').getAttribute('data-dl-act'), 'source');
    await page.keyboard.press('Escape');
    await exportMenu.waitFor({ state: 'detached' });
    assert.equal(await exportMore.getAttribute('aria-expanded'), 'false');
    assert.equal(await exportMore.evaluate(button => button === document.activeElement), true);

    await page.locator('#clipStagePrev').click();
    assert.match(await count.textContent(), /3\s*(из|of)\s*3/);
    await page.locator('#clipStageNext').click();
    assert.match(await count.textContent(), /1\s*(из|of)\s*3/);
    assert.equal(await firstTitle.inputValue(), 'Название после правки');
    await page.locator('#clipStageNext').click();
    assert.match(await count.textContent(), /2\s*(из|of)\s*3/);
    await page.locator('#clipStageClose').focus();
    await page.keyboard.press('ArrowRight');
    assert.match(await count.textContent(), /3\s*(из|of)\s*3/);
    await page.keyboard.press('ArrowLeft');
    assert.match(await count.textContent(), /2\s*(из|of)\s*3/);

    const play = async () => {
      await page.locator('#clipStage .clip:not([hidden]) .clip__player').evaluate(video => video.play());
      await page.waitForFunction(() => {
        const video = document.querySelector('#clipStage .clip:not([hidden]) .clip__player');
        return video && !video.paused;
      });
    };
    const assertPaused = async clipKey => page.waitForFunction(key => {
      const video = document.querySelector(`#clipStage .clip[data-clip-key="${key}"] .clip__player`);
      return video && video.paused;
    }, clipKey);
    await play();
    const switchedClipKey = await page.locator('#clipStage .clip:not([hidden]) .clip__player')
      .evaluate(video => video.closest('.clip').dataset.clipKey);
    await page.locator('#clipStageNext').click();
    await assertPaused(switchedClipKey);
    await play();
    const escapeClipKey = await page.locator('#clipStage .clip:not([hidden]) .clip__player')
      .evaluate(video => video.closest('.clip').dataset.clipKey);
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    await assertPaused(escapeClipKey);

    await tiles.first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    await play();
    const closeClipKey = await page.locator('#clipStage .clip:not([hidden]) .clip__player')
      .evaluate(video => video.closest('.clip').dataset.clipKey);
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    await assertPaused(closeClipKey);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('legacy clip editor subtitle panel updates once and retains its preference', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'clip-editor-subs-job')
      .replaceAll('<uuid:2>', 'clip-editor-subs-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    reply.clips[0].words = true;
    reply.clips[0].subtitle_lines = 4;
    reply.clips[1].words = true;
    reply.clips[1].subtitle_lines = 4;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'clip-editor-subs-job' } },
      'GET /api/jobs/clip-editor-subs-job': { status: 200, body: reply },
      'GET /api/clips/subtitles': { status: 200, body: { subtitles: [] } },
      'POST /api/clips/rerender-title': { status: 400, body: { detail: 'test refusal' } },
    });
    await page.route('**/files/**', route => route.fulfill({
      status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')),
    }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length >= 2);

    const tiles = page.locator('#clipDeck .cliptile');
    await tiles.first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    const subsTab = card.locator('.clip__tab[data-tab="subs"]');
    await subsTab.click();
    const toggle = card.locator('.clip__subs-on');
    await toggle.waitFor();
    assert.equal(await toggle.getAttribute('aria-pressed'), 'true');
    // A single click must produce exactly one state transition (one delegated React handler).
    await toggle.click();
    assert.equal(await toggle.getAttribute('aria-pressed'), 'false');
    await toggle.click();
    assert.equal(await toggle.getAttribute('aria-pressed'), 'true');

    const style = card.locator('.clip__subs-style[data-sub-style="marker_box"]');
    await style.click();
    assert.equal(await style.getAttribute('aria-pressed'), 'true');
    const position = card.locator('.clip__subs-pos[data-sub-pos="middle"]');
    await position.click();
    assert.equal(await position.getAttribute('aria-pressed'), 'true');
    assert.match(await subsTab.locator('.clip__tab-val').textContent(), /плашка|центру/i);

    const preferenceKey = await card.evaluate(el => `peakclip:subs:${el.dataset.runId}:${el.dataset.candidate}`);
    const saved = await page.evaluate(key => JSON.parse(localStorage.getItem(key)), preferenceKey);
    assert.deepEqual(saved, { enabled: true, style: 'marker_box', position: 'middle' });

    await page.locator('#clipStageNext').click();
    const nextCard = page.locator('#clipStage .clip:not([hidden])');
    // The selected tab follows the user to the next clip; clicking it again closes it.
    await nextCard.locator('.clip__panel[data-tab="subs"]').waitFor({ state: 'visible' });
    assert.equal(await nextCard.locator('.clip__subs-style[data-sub-style="marker_box"]').getAttribute('aria-pressed'), 'false');
    await nextCard.locator('.clip__subs-style[data-sub-style="neon_drop"]').click();
    assert.equal(await nextCard.locator('.clip__subs-style[data-sub-style="neon_drop"]').getAttribute('aria-pressed'), 'true');
    await page.locator('#clipStagePrev').click();
    assert.equal(await card.locator('.clip__subs-style[data-sub-style="marker_box"]').getAttribute('aria-pressed'), 'true',
      'switching clips keeps their subtitle choices independent');

    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    await tiles.first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const reopened = page.locator('#clipStage .clip:not([hidden])');
    await reopened.locator('.clip__tab[data-tab="subs"]').click();
    assert.equal(await reopened.locator('.clip__subs-on').getAttribute('aria-pressed'), 'true');
    assert.equal(await reopened.locator('.clip__subs-style[data-sub-style="marker_box"]').getAttribute('aria-pressed'), 'true');
    assert.equal(await reopened.locator('.clip__subs-pos[data-sub-pos="middle"]').getAttribute('aria-pressed'), 'true');
    const burnRequest = page.waitForRequest(request => request.method() === 'POST' &&
      request.url().includes('/api/clips/rerender-title'));
    await reopened.locator('.clip__title-input').press('Control+Enter');
    const burnPayload = (await burnRequest).postDataJSON();
    assert.deepEqual(burnPayload.subtitles, { enabled: true, style: 'marker_box', position: 'middle' });
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('undoing deletion restores the server version instead of a removed card selection', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'undo-version-job')
      .replaceAll('<uuid:2>', 'undo-version-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const versions = [
      { id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true },
      { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: false },
    ];
    reply.clips[0].versions = versions;
    reply.clips[0].active_version = 'v1';
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'undo-version-job' } },
      'GET /api/jobs/undo-version-job': { status: 200, body: reply },
      'POST /api/clips/switch-version': { status: 200, body: {
        ok: true, version_id: 'v2', active_version: 'v2',
        versions: versions.map(version => ({ ...version, active: version.version_id === 'v2' })),
        title: reply.clips[0].title, url: reply.clips[0].url,
        vertical_url: reply.clips[0].vertical_url, subtitle_url: reply.clips[0].subtitle_url,
        title_style: null, color_grade: null, restored: false,
      } },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    const tile = page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]');
    await tile.waitFor();
    await tile.click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipsList .clip[data-server-key="uid-c1"]');
    await card.locator('.clip__ver[data-version-id="v2"]').click();
    await page.waitForFunction(() => document.querySelector('#clipsList .clip[data-server-key="uid-c1"] .clip__ver.is-active')
      ?.dataset.versionId === 'v2');
    await page.locator('#clipStageClose').click();
    await tile.hover();
    await tile.locator('.cliptile__act--delete').click();
    await card.waitFor({ state: 'detached' });
    await page.locator('#clipToasts .cliptoast__undo').click();
    await card.locator('.clip__ver.is-active').waitFor({ state: 'attached' });
    assert.equal(await card.locator('.clip__ver.is-active').getAttribute('data-version-id'), 'v1',
      'the restored card uses the last server snapshot rather than the removed card selection');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('switching clip versions restores baked subtitle controls and keeps live edits in the burn payload', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'clip-editor-version-job')
      .replaceAll('<uuid:2>', 'clip-editor-version-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const versions = [
      { id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true,
        title: 'Клип c1', title_off: false, subtitles: null },
      { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: false,
        title: 'Клип c1', title_off: false,
        subtitles: { style: 'neon_drop', position: 'top' } },
    ];
    reply.clips[0].words = true;
    reply.clips[0].subtitle_lines = 4;
    reply.clips[0].versions = versions;
    reply.clips[0].active_version = 'v1';
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'clip-editor-version-job' } },
      'GET /api/jobs/clip-editor-version-job': { status: 200, body: reply },
      'GET /api/clips/subtitles': { status: 200, body: { subtitles: [] } },
      'POST /api/clips/switch-version': { status: 200, body: {
        // Synthetic API response: models the public clip_versions.response payload.
        ok: true, version_id: 'v2', active_version: 'v2', versions: versions.map(version => ({
          ...version, active: version.version_id === 'v2',
        })),
        title: 'Клип c1', title_style: null, color_grade: null, restored: false,
        music: null, footage: null,
        url: '/files/clip-editor-version-job/clip_1_0-01-00_Клип c1.mp4',
        vertical_url: null, subtitle_url: '/files/clip-editor-version-job/clip_1_0-01-00_Клип c1.ass',
      } },
      'POST /api/clips/rerender-title': { status: 400, body: { detail: 'test refusal' } },
    });
    await page.route('**/files/**', route => route.fulfill({
      status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')),
    }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length >= 2);

    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="subs"]').click();
    const originalClipUrl = await card.locator('.clip__title-input').getAttribute('data-orig-url');
    const style = card.locator('.clip__subs-style[data-sub-style="neon_drop"]');
    const position = card.locator('.clip__subs-pos[data-sub-pos="top"]');
    await card.locator('.clip__ver[data-version-id="v2"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__ver.is-active')
      ?.dataset.versionId === 'v2');
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden])')?.classList.contains('is-baked'));
    assert.equal(await style.getAttribute('aria-pressed'), 'true', 'active version style is restored in React controls');
    assert.equal(await position.getAttribute('aria-pressed'), 'true', 'active version position is restored in React controls');
    assert.equal(await card.locator('.clip__title-input').getAttribute('data-orig-url'), originalClipUrl,
      'switching versions keeps the original clip link for recovery');
    assert.equal(await card.locator('.clip__download').evaluate(button => button.classList.contains('is-burn')),
      false, 'controls matching the active file do not ask for a redundant burn');

    await card.locator('.clip__subs-pos[data-sub-pos="middle"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden])')?.classList.contains('is-live'));
    assert.equal(await card.locator('.clip__download').evaluate(button => button.classList.contains('is-burn')),
      true, 'a changed live subtitle choice marks the file as needing a burn');

      // The active file belongs to the editor store; legacy data attributes
      // are only a projection and may be stale after a React remount.
      await card.locator('.clip__title-input').evaluate(field => {
        field.dataset.url = '/files/stale-card.mp4';
        field.dataset.sub = '/files/stale-card.ass';
      });
    const burnRequest = page.waitForRequest(request => request.method() === 'POST' &&
      request.url().includes('/api/clips/rerender-title'));
    await card.locator('.clip__title-input').press('Control+Enter');
    const burnPayload = (await burnRequest).postDataJSON();
    assert.equal(burnPayload.clip_url, '/files/clip-editor-version-job/clip_1_0-01-00_Клип c1.mp4');
    assert.equal(burnPayload.subtitle_url, '/files/clip-editor-version-job/clip_1_0-01-00_Клип c1.ass');
    assert.deepEqual(burnPayload.subtitles, { enabled: true, style: 'neon_drop', position: 'middle' });
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('switching clip versions restores the baked title style before further edits', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'clip-editor-title-job')
      .replaceAll('<uuid:2>', 'clip-editor-title-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const baseStyle = { colour: '#FFFFFF', size: 1, outline: 4, shadow: 2, plate: false,
      plate_colour: '#000000', plate_alpha: 0.55, plate_radius: 16, position: 'center',
      duration: 2.5, mode: 'intro' };
    const bakedStyle = { ...baseStyle, colour: '#FF0000', size: 1.4, position: 'top' };
    const versions = [
      { id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true, title: 'Клип c1', title_off: false },
      { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: false, title: 'Версия два', title_off: false },
    ];
    reply.clips[0].versions = versions;
    reply.clips[0].active_version = 'v1';
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 200, body: { profiles: { tiktok_classic: baseStyle }, bounds: {},
        base_size: { tiktok_classic: 108 } } },
      'POST /api/jobs': { status: 202, body: { job_id: 'clip-editor-title-job' } },
      'GET /api/jobs/clip-editor-title-job': { status: 200, body: reply },
      'POST /api/clips/switch-version': { status: 200, body: {
        // Synthetic public-response-shaped payload; backend compatibility is checked separately.
        ok: true, version_id: 'v2', active_version: 'v2', versions: versions.map(version => ({
          ...version, active: version.version_id === 'v2',
        })), title: 'Версия два', title_style: bakedStyle, color_grade: null, restored: false,
        music: null, footage: null, url: '/files/clip-editor-title-job/title-v2.mp4',
        vertical_url: null, subtitle_url: null,
      } },
      'POST /api/clips/rerender-title': { status: 400, body: { detail: 'test refusal' } },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length >= 2);
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="title"]').click();
    assert.equal(await card.locator('[data-knob="colour"]').inputValue(), '#ffffff');
    await card.locator('.clip__ver[data-version-id="v2"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__ver.is-active')
      ?.dataset.versionId === 'v2');
    assert.equal(await card.locator('.clip__title-input').inputValue(), 'Версия два');
    assert.match(await card.locator('.clip__title-overlay-text').textContent(), /ВЕРСИЯ ДВА/i);
    assert.equal(await card.locator('[data-knob="colour"]').inputValue(), '#ff0000');
    assert.equal(await card.locator('[data-knob="size"]').inputValue(), '1.4');
    assert.equal(await card.locator('.clip__pos button[data-pos="top"]').getAttribute('aria-pressed'), 'true');
    assert.equal(await card.locator('.clip__title-overlay').getAttribute('data-position'), 'top');
    assert.equal(await card.locator('.clip__download').evaluate(link => link.classList.contains('is-burn')),
      false, 'restored controls must agree with the active MP4');
    await card.locator('[data-knob="colour"]').fill('#00ff00');
    await card.locator('.clip__pos button[data-pos="bottom"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__title-overlay')
      ?.dataset.position === 'bottom');
    assert.equal(await card.locator('[data-knob="colour"]').inputValue(), '#00ff00');
    assert.equal(await card.locator('.clip__download').evaluate(link => link.classList.contains('is-burn')),
      true, 'a live style edit must ask to burn the changed preview');
    await page.locator('#clipStageNext').click();
    const nextCard = page.locator('#clipStage .clip:not([hidden])');
    await nextCard.locator('.clip__tab[data-tab="title"]').click();
    assert.equal(await nextCard.locator('[data-knob="colour"]').inputValue(), '#00ff00',
      'title formatting is shared across the run');
    await page.locator('#clipStagePrev').click();
    assert.equal(await card.locator('[data-knob="colour"]').inputValue(), '#00ff00');
    const titleTab = card.locator('.clip__tab[data-tab="title"]');
    if (await titleTab.getAttribute('aria-expanded') !== 'true') await titleTab.click();
    await card.locator('.clip__preset-name').fill('Зелёный');
    await card.locator('.clip__preset-save-btn').click();
    assert.equal(await card.locator('.clip__preset-name').inputValue(), '');
    assert.equal(await card.locator('.clip__preset-apply').count(), 1);
    await card.locator('[data-knob="colour"]').fill('#0000ff');
    await card.locator('.clip__preset-apply').click();
    assert.equal(await card.locator('[data-knob="colour"]').inputValue(), '#00ff00',
      'saved preset must restore the shared title controls');
    await card.locator('.clip__preset-del').click();
    assert.equal(await card.locator('.clip__preset-apply').count(), 0);
    await card.locator('[data-tab-clear="title"]').click();
    assert.equal(await card.locator('.clip__title-overlay').evaluate(layer => layer.classList.contains('is-off')), true);
    assert.equal(await card.locator('[data-knob="colour"]').isDisabled(), true);
    await card.locator('[data-title-return]').click();
    assert.equal(await card.locator('.clip__title-overlay').evaluate(layer => layer.classList.contains('is-off')), false);
    assert.equal(await card.locator('[data-knob="colour"]').isEnabled(), true);
    const burnRequest = page.waitForRequest(request => request.method() === 'POST' &&
      request.url().includes('/api/clips/rerender-title'));
    await card.locator('.clip__title-input').press('Control+Enter');
    const burnPayload = (await burnRequest).postDataJSON();
    assert.equal(burnPayload.title_style.colour, '#00ff00');
    assert.equal(burnPayload.title_style.position, 'bottom');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('manual framing controls keep crop state in the rerender request', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'clip-editor-frame-job')
      .replaceAll('<uuid:2>', 'clip-editor-frame-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    let framingPosts = 0;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'clip-editor-frame-job' } },
      'GET /api/jobs/clip-editor-frame-job': { status: 200, body: reply },
      'POST /api/clips/rerender-framing': () => ++framingPosts === 1
        ? { status: 400, body: { detail: 'test refusal' } }
        : { status: 401, body: {} },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="frame"]').click();
    const manual = card.locator('.clip__framing-mode-btn[data-mode="manual"]');
    await manual.click();
    assert.equal(await manual.getAttribute('aria-pressed'), 'true');
    assert.equal(await card.locator('.clip__crop-editor').isVisible(), true);
    const lock = card.locator('.clip__crop-lock');
    await lock.click();
    assert.equal(await lock.getAttribute('aria-pressed'), 'false');
    await card.locator('.clip__crop-center').click();
    const box = card.locator('.clip__crop-box');
    const before = await box.evaluate(el => el.style.left);
    const bounds = await card.locator('.clip__crop-container').boundingBox();
    assert.ok(bounds?.width > 0 && bounds.height > 0);
    const handle = card.locator('.clip__crop-handle[data-handle="se"]');
    await handle.scrollIntoViewIfNeeded();
    const point = await handle.boundingBox();
    assert.ok(point);
    await page.mouse.move(point.x + point.width / 2, point.y + point.height / 2);
    await page.mouse.down();
    await page.mouse.move(point.x + point.width / 2 + 20, point.y + point.height / 2 + 12, { steps: 3 });
    await page.mouse.up();
    assert.notEqual(await box.evaluate(el => el.style.width), '31.64%');
    assert.equal(await box.evaluate(el => el.style.left), before);
    const request = page.waitForRequest(req => req.method() === 'POST' && req.url().includes('/api/clips/rerender-framing'));
    await card.locator('.btn--rerender-framing').click();
    const framingPost = await request;
    assert.ok(framingPost.headers()['idempotency-key'], 'framing request carries a retry key');
    const payload = framingPost.postDataJSON();
    assert.equal(payload.mode, 'manual');
    assert.ok(payload.manual_crop.width > 0.3164);
    assert.equal(payload.manual_crop.x, 0.3418);
    await card.locator('.clip__framing-status.is-refusal').waitFor();
    assert.match(await card.locator('.clip__framing-status').textContent(), /test refusal/);
    await card.locator('.btn--rerender-framing').click();
    await page.locator('.auth--sheet [role="dialog"]').waitFor();
    assert.equal(framingPosts, 2, 'second render reached the server before the sign-in prompt');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('manual crop editor reads the clean master of a storage-signed clip from the server', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'clip-editor-signed-frame-job')
      .replaceAll('<uuid:2>', 'clip-editor-signed-frame-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    // В сервисе ссылка клипа — подписанный адрес хранилища, а чистого мастера
    // в хранилище нет: соседа *.clean.mp4 к такой ссылке не приписать.
    const signed = 'https://storage.example/b/runs/7/v1/clip.mp4?X-Amz-Signature=abc';
    reply.clips[0].url = signed;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'clip-editor-signed-frame-job' } },
      'GET /api/jobs/clip-editor-signed-frame-job': { status: 200, body: reply },
      'GET /api/clips/source': { status: 404, body: { detail: { code: 'no_source' } } },
    });
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="frame"]').click();
    await card.locator('.clip__framing-mode-btn[data-mode="manual"]').click();
    const source = new URL(await card.locator('.clip__crop-source').getAttribute('src'), site.base);
    assert.equal(source.pathname, '/api/clips/source', 'crop editor asks the server for the clean master');
    assert.equal(source.searchParams.get('clip'), signed);
    assert.equal(source.searchParams.get('target'), 'horizontal');
    assert.equal(source.hash, '#t=0.1');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('framing render resolves queued success, refusal, error and expired session from API fixtures', { timeout: 90_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const jobId = 'frame-fixture-job';
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', jobId)
      .replaceAll('<uuid:2>', `${jobId}-run`).replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    reply.ranking_groups = { mode: 'chat_ml_union' };
    const ranks = { c1: [1, 2], c2: [2, null], c3: [null, 1] };
    reply.clips.forEach(clip => Object.assign(clip, {
      ranking_mode: 'chat_ml_union', chat_rank: ranks[clip.candidate_id][0], ml_rank: ranks[clip.candidate_id][1],
    }));
    const postFixture = fixture('POST /api/clips/rerender-framing', 'queued').response;
    const pollFixture = name => fixture('GET /api/renders/{render_id}', name).response;
    const prepared = name => JSON.parse(JSON.stringify(pollFixture(name).body)
      .replaceAll('<uuid:1>', jobId).replaceAll('<uuid:2>', jobId).replaceAll('<ts>', '123'));
    let posts = 0;
    let polls = 0;
    let releaseFirst;
    const firstPost = new Promise(resolve => { releaseFirst = resolve; });
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: jobId } },
      [`GET /api/jobs/${jobId}`]: { status: 200, body: reply },
      'POST /api/clips/rerender-framing': () => {
        posts += 1;
        if (posts === 1) return firstPost;
        if (posts === 4) return { status: 401, body: fixture('POST /api/clips/rerender-framing', 'unauthorized').response.body };
        return { status: postFixture.status, body: { render_id: 'frame-fixture-render' } };
      },
      'GET /api/renders/frame-fixture-render': () => {
        polls += 1;
        const name = posts === 1 ? (polls === 1 ? 'queued' : polls === 2 ? 'running' : 'done')
          : posts === 2 ? 'done_refusal' : 'error';
        return { status: pollFixture(name).status, body: prepared(name) };
      },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 4);
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="frame"]').click();
    await card.locator('.clip__framing-mode-btn[data-mode="manual"]').click();
    await page.clock.install();
    const button = card.locator('.btn--rerender-framing');
    const initialPost = page.waitForRequest(request => request.method() === 'POST'
      && request.url().includes('/api/clips/rerender-framing'));
    await button.click();
    await initialPost;
    await card.locator('.clip__framing-status.is-busy').waitFor();
    assert.equal(await button.isDisabled(), true);
    await button.evaluate(element => element.click());
    assert.equal(posts, 1, 'busy button does not submit a second render');
    releaseFirst({ status: postFixture.status, body: { render_id: 'frame-fixture-render' } });
    await card.locator('.clip__framing-status').getByText(/Ожидает свободного GPU/).waitFor({ timeout: 3_000 });
    // Advance the fake clock only after the poll it started has reached the
    // route: one real tick was not always enough, and a second advance then
    // let the next poll through as well (flaky 'actual: 2').
    const pollUntil = async count => {
      for (let step = 0; polls < count && step < 4; step += 1) {
        const before = polls;
        await page.clock.runFor(1_100);
        for (let wait = 0; polls === before && wait < 20; wait += 1)
          await new Promise(resolve => setTimeout(resolve, 50));
      }
      assert.equal(polls, count, `poll ${count} should have arrived after advancing the clock`);
    };
    await pollUntil(1);
    await pollUntil(2);
    await card.locator('.clip__framing-status').getByText(/Рендер кадрирования/).waitFor();
    await pollUntil(3);
    await card.locator('.clip__framing-status.is-success').waitFor();
    assert.match(await card.locator('.clip__framing-status').textContent(), /Готово: версия v2 \(manual\)/);
    await page.waitForFunction(() => [...document.querySelectorAll('#clipsList .clip[data-server-key="uid-c1"]')]
      .length === 2 && [...document.querySelectorAll('#clipsList .clip[data-server-key="uid-c1"]')]
      .every(clip => clip.querySelector('.clip__ver.is-active')?.getAttribute('data-version-id') === 'v2'
        && clip.querySelector('.clip__title-input')?.dataset.vurl?.includes('_vertical.mp4?t=123')));
    assert.equal(polls, 3, 'queued followed by running and done');

    await button.click();
    await page.clock.runFor(1_100);
    await card.locator('.clip__framing-status.is-refusal').waitFor();
    assert.match(await card.locator('.clip__framing-status').textContent(), /Чистый исходный клип не найден/);

    await button.click();
    await page.clock.runFor(1_100);
    await card.locator('.clip__framing-status.is-error').waitFor();
    assert.match(await card.locator('.clip__framing-status').textContent(), /Перерисовка не завершилась/);

    await button.click();
    await page.locator('.auth--sheet [role="dialog"]').waitFor();
    await card.locator('.clip__framing-status.is-refusal').waitFor();
    assert.match(await card.locator('.clip__framing-status').textContent(), /Сессия закончилась/);
    assert.equal(posts, 4);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('stale framing response cannot update a clip after a new run starts', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const makeReply = jobId => {
      const result = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', jobId)
        .replaceAll('<uuid:2>', `${jobId}-run`).replaceAll('<ts>', '2026-10-21T19:00:00Z'));
      result.clips[0].versions = [
        { id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true, title: 'Clip' },
        { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: false, title: 'Clip' },
      ];
      result.clips[0].active_version = 'v1';
      return result;
    };
    const firstReply = makeReply('clip-editor-stale-frame-job-a');
    const secondReply = makeReply('clip-editor-stale-frame-job-b');
    let releaseOldFraming;
    const oldFramingResponse = new Promise(resolve => { releaseOldFraming = resolve; });
    let starts = 0;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': () => ({ status: 202, body: { job_id: `clip-editor-stale-frame-job-${++starts === 1 ? 'a' : 'b'}` } }),
      'GET /api/jobs/clip-editor-stale-frame-job-a': { status: 200, body: firstReply },
      'GET /api/jobs/clip-editor-stale-frame-job-b': { status: 200, body: secondReply },
      'POST /api/clips/rerender-framing': () => oldFramingResponse,
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const oldCard = page.locator('#clipStage .clip:not([hidden])');
    await oldCard.locator('.clip__tab[data-tab="frame"]').click();
    const framingRequest = page.waitForRequest(request => request.method() === 'POST'
      && request.url().includes('/api/clips/rerender-framing'));
    await oldCard.locator('.btn--rerender-framing').click();
    const oldRequest = await framingRequest;
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);

    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const newCard = page.locator('#clipStage .clip:not([hidden])');
    assert.equal(await oldCard.getAttribute('data-clip-key'), await newCard.getAttribute('data-clip-key'),
      'the new run reuses the same clip key');
    await newCard.locator('.clip__tab[data-tab="frame"]').click();
    const player = newCard.locator('.clip__player');
    const playerBefore = await player.getAttribute('src');
    const versionBefore = await newCard.locator('.clip__ver.is-active').getAttribute('data-version-id');
    const status = newCard.locator('.clip__framing-status');
    const statusBefore = await status.textContent();

    releaseOldFraming({ status: 200, body: { version_id: 'stale-v2', active_version: 'stale-v2',
      versions: [{ id: 'stale-v2', version_id: 'stale-v2', n: 2, kind: 'framing', active: true }],
      mode: 'manual', url: '/files/clip-editor-stale-frame-job-a/stale.mp4', title: 'Stale result' } });
    await oldRequest.response();
    assert.equal(await player.getAttribute('src'), playerBefore, 'old response leaves the new player unchanged');
    assert.equal(await newCard.locator('.clip__ver.is-active').getAttribute('data-version-id'), versionBefore,
      'old response leaves the active version unchanged');
    assert.equal(await status.textContent(), statusBefore, 'old response leaves the new framing status unchanged');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('stale title render cannot update a clip after a new run starts', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const makeReply = jobId => {
      const result = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', jobId)
        .replaceAll('<uuid:2>', `${jobId}-run`).replaceAll('<ts>', '2026-10-21T19:00:00Z'));
      result.clips[0].versions = [
        { id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true, title: 'Clip' },
        { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: false, title: 'Clip' },
      ];
      result.clips[0].active_version = 'v1';
      return result;
    };
    let releaseOldRender;
    const oldRenderResponse = new Promise(resolve => { releaseOldRender = resolve; });
    let starts = 0;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': () => ({ status: 202, body: { job_id: `clip-editor-stale-title-job-${++starts === 1 ? 'a' : 'b'}` } }),
      'GET /api/jobs/clip-editor-stale-title-job-a': { status: 200, body: makeReply('clip-editor-stale-title-job-a') },
      'GET /api/jobs/clip-editor-stale-title-job-b': { status: 200, body: makeReply('clip-editor-stale-title-job-b') },
      'POST /api/clips/rerender-title': () => oldRenderResponse,
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const oldCard = page.locator('#clipStage .clip:not([hidden])');
    await oldCard.locator('.clip__tab[data-tab="title"]').click();
    const renderRequest = page.waitForRequest(request => request.method() === 'POST'
      && request.url().includes('/api/clips/rerender-title'));
    await oldCard.locator('.clip__title-input').press('Control+Enter');
    const oldRequest = await renderRequest;
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);

    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const newCard = page.locator('#clipStage .clip:not([hidden])');
    assert.equal(await oldCard.getAttribute('data-clip-key'), await newCard.getAttribute('data-clip-key'));
    const player = newCard.locator('.clip__player');
    const playerBefore = await player.getAttribute('src');
    const versionBefore = await newCard.locator('.clip__ver.is-active').getAttribute('data-version-id');

    releaseOldRender({ status: 200, body: { version_id: 'stale-v2', active_version: 'stale-v2',
      versions: [{ id: 'stale-v2', version_id: 'stale-v2', n: 2, kind: 'burn', active: true }],
      url: '/files/clip-editor-stale-title-job-a/stale.mp4', title: 'Stale result' } });
    await oldRequest.response();
    assert.equal(await player.getAttribute('src'), playerBefore, 'old title response leaves the new player unchanged');
    assert.equal(await newCard.locator('.clip__ver.is-active').getAttribute('data-version-id'), versionBefore,
      'old title response leaves the active version unchanged');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('title render settles on a replacement card and keeps duplicate requests blocked', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'replacement-title-job')
      .replaceAll('<uuid:2>', 'replacement-title-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    reply.clips[0].versions = [{ id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true }];
    reply.clips[0].active_version = 'v1';
    let releaseRender, renderPosts = 0;
    const renderResponse = new Promise(resolve => { releaseRender = resolve; });
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'replacement-title-job' } },
      'GET /api/jobs/replacement-title-job': { status: 200, body: reply },
      'POST /api/clips/rerender-title': () => { renderPosts++; return renderResponse; },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="title"]').click();
    const request = page.waitForRequest(req => req.method() === 'POST' && req.url().includes('/api/clips/rerender-title'));
    await card.locator('.clip__title-input').press('Control+Enter');
    await request;
    await page.evaluate(() => {
      const old = document.querySelector('#clipsList .clip:not([hidden])');
      old.replaceWith(old.cloneNode(true));
    });
    assert.equal(await card.locator('.clip__title-input').isDisabled(), true,
      'the replacement inherits the in-flight lock');
    await card.locator('.clip__title-input').dispatchEvent('keydown', { key: 'Enter', ctrlKey: true });
    assert.equal(renderPosts, 1, 'the replacement cannot start a second render');
    releaseRender({ status: 200, body: { version_id: 'v2', active_version: 'v2',
      versions: [{ id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: true }],
      url: '/files/replacement-title-job/rendered.mp4', title: 'Rendered title' } });
    await page.waitForFunction(() => document.querySelector('#clipsList .clip:not([hidden]) .clip__player')
      ?.getAttribute('src')?.includes('/files/replacement-title-job/rendered.mp4'));
    assert.equal(await card.locator('.clip__title-input').isDisabled(), false);
    assert.equal(await card.getAttribute('data-burning'), null);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('color controls update the preview and burn request, then reset to neutral', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'clip-editor-color-job')
      .replaceAll('<uuid:2>', 'clip-editor-color-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const versions = [
      { id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true, title: 'Клип c1' },
      { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: false, title: 'Клип c1' },
    ];
    reply.clips[0].versions = versions;
    reply.clips[0].active_version = 'v1';
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 200, body: { profiles: {}, bounds: {},
        color_grade: { defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }, bounds: {} } } },
      'POST /api/jobs': { status: 202, body: { job_id: 'clip-editor-color-job' } },
      'GET /api/jobs/clip-editor-color-job': { status: 200, body: reply },
      'POST /api/clips/switch-version': { status: 200, body: {
        ok: true, version_id: 'v2', active_version: 'v2', versions: versions.map(version => ({
          ...version, active: version.version_id === 'v2',
        })), title: 'Клип c1', title_style: null, restored: false,
        color_grade: { brightness: 0.3, contrast: 1, saturation: 1, gamma: 1 },
        music: null, footage: null, url: '/files/clip-editor-color-job/color-v2.mp4',
        vertical_url: null, subtitle_url: null,
      } },
      'POST /api/clips/rerender-title': { status: 400, body: { detail: 'test refusal' } },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="color"]').click();
    const player = card.locator('.clip__player');
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__player')?.readyState >= 1);
    await player.evaluate(async video => {
      window.__colorPreviewPlayer = video;
      video.muted = true;
      await video.play();
    });
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__player')?.currentTime >= 0.4,
      null, { timeout: 5_000 });
    const beforeEditTime = await player.evaluate(video => { video.pause(); return video.currentTime; });
    const brightness = card.locator('[data-grade="brightness"]');
    await brightness.fill('0.2');
    assert.equal(await player.evaluate(video => video === window.__colorPreviewPlayer), true,
      'editing color keeps the same video element');
    const playbackTime = await player.evaluate(video => video.currentTime);
    assert.ok(Math.abs(playbackTime - beforeEditTime) < 0.1,
      `editing color keeps the playback position: ${playbackTime}`);
    assert.equal(await card.locator('[data-color-out="brightness"]').textContent(), '+0.20');
    assert.match(await card.locator('.clip__player').evaluate(video => video.style.filter), /brightness/);
    assert.match(await card.locator('.clip__tab[data-tab="color"] .clip__tab-val').textContent(), /Яркость|Brightness/i);
    const request = page.waitForRequest(req => req.method() === 'POST' && req.url().includes('/api/clips/rerender-title'));
    await card.locator('.clip__title-input').press('Control+Enter');
    const titlePost = await request;
    assert.ok(titlePost.headers()['idempotency-key'], 'title render carries a retry key');
    assert.equal(titlePost.postDataJSON().color_grade.brightness, 0.2);
    await card.locator('.clip__color-reset').click();
    assert.equal(await brightness.inputValue(), '0');
    assert.equal(await card.locator('.clip__tab[data-tab="color"] .clip__tab-val').textContent(), '');
    await card.locator('.clip__ver[data-version-id="v2"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__ver.is-active')
      ?.dataset.versionId === 'v2');
    assert.equal(await brightness.inputValue(), '0.3', 'version switch restores its baked color controls');
    assert.match(await card.locator('.clip__player').evaluate(video => video.style.filter), /brightness\(1(?:\.000)?\)/);
    assert.equal(await card.locator('.clip__download').evaluate(button => button.classList.contains('is-burn')), false);
    assert.equal(await card.locator('.clip__download').getAttribute('href'), '/files/clip-editor-color-job/color-v2.mp4',
      'export points to the newly selected version');
    await brightness.fill('0.2');
    assert.equal(await card.locator('.clip__download').evaluate(button => button.classList.contains('is-burn')), true);
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__player')
      ?.style.filter.includes('brightness(0.923)'));
    const filterBeforeListChange = await card.locator('.clip__player').evaluate(video => video.style.filter);
    await page.locator('#clipStageClose').click();
    const neighbor = page.locator('#clipDeck .cliptile[data-server-key="uid-c2"]');
    await neighbor.hover();
    await neighbor.locator('.cliptile__act--delete').click();
    await page.locator('#clipToasts .cliptoast__undo').click();
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    assert.equal(await card.locator('.clip__player').evaluate(video => video.style.filter), filterBeforeListChange,
      'rebuilding the deck must preserve the active file’s baked color baseline');
    assert.equal(JSON.parse(await card.locator('.clip__player').getAttribute('data-baked-grade')).brightness, 0.3);
    const primaryRequest = page.waitForRequest(req => req.method() === 'POST' && req.url().includes('/api/clips/rerender-title'));
    await card.locator('.clip__download').click();
    assert.equal((await primaryRequest).postDataJSON().color_grade.brightness, 0.2,
      'primary export action sends the current edit to the burn endpoint');
    await card.locator('.clip__title-status.is-error').waitFor();
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('color edits stay in sync between the chat and ML cards for one clip', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'color-twin-job')
      .replaceAll('<uuid:2>', 'color-twin-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    reply.clips = [{ ...reply.clips[0], ranking_mode: 'chat_ml_union', chat_rank: 1, ml_rank: 1 }];
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 200, body: { profiles: {}, bounds: {},
        color_grade: { defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }, bounds: {} } } },
      'POST /api/jobs': { status: 202, body: { job_id: 'color-twin-job' } },
      'GET /api/jobs/color-twin-job': { status: 200, body: reply },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 2);
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const chat = page.locator('#clipsList .clip[data-clip-key^="chat-"]');
    const ml = page.locator('#clipsList .clip[data-clip-key^="ml-"]');
    await chat.locator('.clip__tab[data-tab="color"]').click();
    await chat.locator('[data-grade="brightness"]').fill('0.2');
    await page.waitForFunction(() => document.querySelector('#clipsList .clip[data-clip-key^="ml-"] [data-grade="brightness"]')?.value === '0.2');
    assert.equal(await ml.locator('[data-color-out="brightness"]').textContent(), '+0.20');
    assert.match(await ml.locator('.clip__player').evaluate(video => video.style.filter), /brightness/);
    assert.equal(await ml.getAttribute('data-touched'), '1');
    await page.locator('#clipStageNext').click();
    await ml.locator('.clip__color-reset').click();
    await page.waitForFunction(() => document.querySelector('#clipsList .clip[data-clip-key^="chat-"] [data-grade="brightness"]')?.value === '0');
    assert.equal(await chat.locator('.clip__tab[data-tab="color"] .clip__tab-val').textContent(), '');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

// Baseline before moving color preview and version restoration out of legacy.js.
test('color edits, version changes, and reset stay paired across chat and ML', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'color-version-job')
      .replaceAll('<uuid:2>', 'color-version-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const versions = [
      { id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true, title: 'Клип c1' },
      { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: false, title: 'Клип c1' },
    ];
    reply.clips = [{ ...reply.clips[0], ranking_mode: 'chat_ml_union', chat_rank: 1, ml_rank: 1,
      color_grade: null, versions, active_version: 'v1' }];
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 200, body: { profiles: {}, bounds: {}, color_grade: {
        defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }, bounds: {},
      } } },
      'POST /api/jobs': { status: 202, body: { job_id: 'color-version-job' } },
      'GET /api/jobs/color-version-job': { status: 200, body: reply },
      'POST /api/clips/switch-version': request => {
        const id = request.postDataJSON().version_id;
        const original = id === 'v1';
        return { status: 200, body: { ok: true, version_id: id, active_version: id,
          versions: versions.map(version => ({ ...version, active: version.version_id === id })),
          title: 'Клип c1', title_style: null, restored: original,
          color_grade: original ? null : { brightness: 0.3, contrast: 1, saturation: 1, gamma: 1 },
          music: null, footage: null, url: `/files/color-version-job/${id}.mp4`,
          vertical_url: null, subtitle_url: null } };
      },
      'POST /api/clips/rerender-title': { status: 400, body: { detail: 'test refusal' } },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 2);
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const chat = page.locator('#clipsList .clip[data-clip-key^="chat-"]');
    const ml = page.locator('#clipsList .clip[data-clip-key^="ml-"]');
    await chat.locator('.clip__tab[data-tab="color"]').click();
    await chat.locator('[data-grade="brightness"]').fill('0.2');
    await page.waitForFunction(() => document.querySelector('#clipsList .clip[data-clip-key^="ml-"] [data-grade="brightness"]')?.value === '0.2');
    assert.match(await ml.locator('.clip__player').evaluate(video => video.style.filter), /brightness\(1\.2/);
    const firstBurn = page.waitForRequest(req => req.method() === 'POST' && req.url().includes('/api/clips/rerender-title'));
    await chat.locator('.clip__title-input').press('Control+Enter');
    assert.equal((await firstBurn).postDataJSON().color_grade.brightness, 0.2);
    await chat.locator('.clip__title-status.is-error').waitFor();
    await chat.locator('.clip__ver[data-version-id="v2"]').click();
    await page.waitForFunction(() => [...document.querySelectorAll('#clipsList .clip [data-grade="brightness"]')]
      .length === 2 && [...document.querySelectorAll('#clipsList .clip [data-grade="brightness"]')]
        .every(control => control.value === '0.3'));
    for (const card of [chat, ml]) {
      assert.match(await card.locator('.clip__player').evaluate(video => video.style.filter), /brightness\(1(?:\.000)?\)/);
      assert.equal(JSON.parse(await card.locator('.clip__player').getAttribute('data-baked-grade')).brightness, 0.3);
    }
    await chat.locator('.clip__ver[data-version-id="v1"]').click();
    await page.waitForFunction(() => [...document.querySelectorAll('#clipsList .clip [data-grade="brightness"]')]
      .length === 2 && [...document.querySelectorAll('#clipsList .clip [data-grade="brightness"]')]
        .every(control => control.value === '0'));
    for (const card of [chat, ml]) {
      assert.equal(await card.locator('.clip__player').getAttribute('data-baked-grade'), null);
      assert.match(await card.locator('.clip__player').evaluate(video => video.style.filter), /brightness\(1(?:\.000)?\)/);
    }
    await page.locator('#clipStageNext').click();
    await ml.locator('[data-grade="brightness"]').fill('0.2');
    await page.waitForFunction(() => document.querySelector('#clipsList .clip[data-clip-key^="chat-"] [data-grade="brightness"]')?.value === '0.2');
    await ml.locator('.clip__color-reset').click();
    await page.waitForFunction(() => document.querySelector('#clipsList .clip[data-clip-key^="chat-"] [data-grade="brightness"]')?.value === '0');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

// Records the current late-metadata behavior before the separate color fix.
test('color metadata arriving after a card initializes its panel and preview', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  let releaseMeta;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'late-color-job')
      .replaceAll('<uuid:2>', 'late-color-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const running = { ...reply, status: 'running' };
    const metaGate = new Promise(resolve => { releaseMeta = resolve; });
    let finishRun = false;
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': async () => {
        await metaGate;
        return { status: 200, body: { profiles: {}, bounds: {}, color_grade: {
          defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }, bounds: {},
        } } };
      },
      'POST /api/jobs': { status: 202, body: { job_id: 'late-color-job' } },
      'GET /api/jobs/late-color-job': () => ({ status: 200, body: finishRun ? reply : running }),
      'POST /api/clips/rerender-title': { status: 400, body: { detail: 'test refusal' } },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    const card = page.locator('#clipsList .clip').first();
    await card.waitFor({ state: 'attached' });
    await card.evaluate(node => { window.__earlyColorCard = node; });
    await card.locator('.clip__player').evaluate(node => { window.__earlyColorPlayer = node; });
    assert.equal(await card.locator('.clip__color').count(), 0, 'no color state before metadata');
    assert.equal(await card.locator('.clip__player').evaluate(video => video.style.filter), '');
    const metaResponse = page.waitForResponse(response => response.url().endsWith('/api/title-style'));
    releaseMeta();
    await metaResponse;
    await page.waitForFunction(async () => {
      const { titleStyleMetaStore } = await import('/src/features/clip-editor/titleStyleMetaStore.ts');
      return titleStyleMetaStore.getSnapshot()?.color_grade?.defaults?.brightness === 0;
    });
    await card.locator('.clip__color').waitFor({ state: 'attached', timeout: 5000 });
    assert.equal(await card.locator('.clip__player').evaluate(node => node === window.__earlyColorPlayer), true,
      'late metadata keeps the playing video element');
    assert.notEqual(await card.locator('.clip__player').evaluate(video => video.style.filter), '',
      'late metadata initializes the preview before another job poll');
    const doneResponse = page.waitForResponse(async response =>
      response.url().includes('/api/jobs/late-color-job') && (await response.json()).status === 'done');
    finishRun = true;
    await doneResponse;
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    assert.equal(await card.evaluate(node => node === window.__earlyColorCard), true);
    assert.equal(await card.locator('.clip__color').count(), 1, 'retained card keeps its color controls');
    const request = page.waitForRequest(req => req.method() === 'POST' && req.url().includes('/api/clips/rerender-title'));
    await card.locator('.clip__title-input').press('Control+Enter');
    assert.deepEqual((await request).postDataJSON().color_grade,
      { brightness: 0, contrast: 1, saturation: 1, gamma: 1 },
      'later render uses the initialized color state');
    await card.locator('.clip__title-status.is-error').waitFor();
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    releaseMeta?.();
    await browser?.close();
    await site.close();
  }
});

test('a fresh card and a clip restored after undo take their color from the server', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'fresh-color-job')
      .replaceAll('<uuid:2>', 'fresh-color-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    let serverGrade = null;
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 200, body: { profiles: {}, bounds: {}, color_grade: {
        defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }, bounds: {},
      } } },
      'POST /api/jobs': { status: 202, body: { job_id: 'fresh-color-job' } },
      'GET /api/jobs/fresh-color-job': () => ({ status: 200, body: { ...reply,
        status: serverGrade ? 'done' : 'running',
        clips: reply.clips.map((clip, index) => index < 2
          ? { ...clip, color_grade: index === 0 ? serverGrade : serverGrade && {
            brightness: 0.4, contrast: 1, saturation: 1, gamma: 1,
          } } : clip) } }),
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.waitForFunction(async () => {
      const { titleStyleMetaStore } = await import('/src/features/clip-editor/titleStyleMetaStore.ts');
      return !!titleStyleMetaStore.getSnapshot()?.color_grade?.defaults;
    });
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    const card = page.locator('#clipsList .clip').first();
    await card.waitFor({ state: 'attached' });
    await card.locator('[data-grade="brightness"]').waitFor({ state: 'attached' });
    await card.evaluate(node => { window.__firstColorCard = node; });
    assert.equal(await card.locator('[data-grade="brightness"]').inputValue(), '0');
    const touched = page.locator('#clipsList .clip').nth(1);
    await touched.evaluate(node => { window.__touchedColorCard = node; });
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c2"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    await touched.locator('.clip__tab[data-tab="color"]').click();
    await touched.locator('[data-grade="brightness"]').fill('0.2');
    await page.locator('#clipStageClose').click();
    const changedResponse = page.waitForResponse(async response => response.url().includes('/api/jobs/fresh-color-job')
      && (await response.json()).clips?.[0]?.color_grade?.brightness === 0.3);
    serverGrade = { brightness: 0.3, contrast: 1, saturation: 1, gamma: 1 };
    await changedResponse;
    await page.waitForFunction(() => {
      const card = document.querySelector('#clipsList .clip');
      return card && card !== window.__firstColorCard && card.querySelector('.clip__player')?.dataset.bakedGrade;
    });
    assert.equal(await card.locator('[data-grade="brightness"]').inputValue(), '0.3',
      'the replacement takes the new server grade');
    assert.equal(JSON.parse(await card.locator('.clip__player').getAttribute('data-baked-grade')).brightness, 0.3);
    assert.match(await card.locator('.clip__player').evaluate(video => video.style.filter),
      /brightness\(1(?:\.000)?\)/, 'the preview no longer darkens a file with baked brightness');
    assert.equal(await touched.evaluate(node => node === window.__touchedColorCard), true,
      'a card with a local color edit keeps its DOM node');
    assert.equal(await touched.locator('[data-grade="brightness"]').inputValue(), '0.2',
      'a touched card keeps its local grade despite a newer server grade');
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    if (!await card.locator('.clip__panel[data-tab="color"]').isVisible()) {
      await card.locator('.clip__tab[data-tab="color"]').click();
    }
    await card.locator('[data-grade="brightness"]').fill('0.2');
    await page.locator('#clipStageClose').click();
    const tile = page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]');
    await tile.hover();
    await tile.locator('.cliptile__act--delete').click();
    await page.waitForFunction(() => !document.querySelector('#clipDeck .cliptile[data-server-key="uid-c1"]'));
    await page.locator('#clipToasts .cliptoast__undo').click();
    await page.waitForFunction(() => document.querySelector('#clipsList .clip .clip__color [data-grade="brightness"]'));
    assert.equal(await card.locator('[data-grade="brightness"]').inputValue(), '0.3',
      'undo creates a new card with the server grade, not the deleted edit');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('music chart search and picks remain linked to the selected clip', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    await page.addInitScript(() => {
      window.Audio = class PreviewAudio extends EventTarget {
        constructor() {
          super();
          this.src = '';
          this.currentTime = 0;
          this.volume = 1;
          this.paused = true;
        }
        play() { this.paused = false; this.dispatchEvent(new Event('playing')); return Promise.resolve(); }
        pause() { this.paused = true; }
      };
    });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'clip-editor-music-job')
      .replaceAll('<uuid:2>', 'clip-editor-music-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const tracks = Array.from({ length: 11 }, (_, index) => ({
      id: `chart-${index + 1}`, artist: 'Mira', title: `Chart ${index + 1}`,
      position: index + 1, preview: `/files/clip-editor-music-job/audio-${index + 1}.mp3`,
      tiktok: 'https://www.tiktok.com/music/example',
    }));
    const searchTrack = { id: 'search-1', artist: 'Noah', title: 'Night Drive', position: 1,
      preview: '/files/clip-editor-music-job/search.mp3', tiktok: 'https://www.tiktok.com/music/search' };
    const softTrack = { ...searchTrack, id: 'search-2', title: 'Soft Light' };
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'clip-editor-music-job' } },
      'GET /api/jobs/clip-editor-music-job': { status: 200, body: reply },
      'GET /api/music/trends': { status: 200, body: { tracks, burn: true, full: false, stale: false } },
      'GET /api/music/search': async (_request, url) => {
        if (url.searchParams.get('q') === 'slow') await new Promise(resolve => setTimeout(resolve, 1500));
        return { status: 200, body: { tracks: [url.searchParams.get('q') === 'soft' ? softTrack : searchTrack] } };
      },
      'GET /api/music/peaks/chart-1': { status: 200, body: { duration: 30, peaks: [0.2, 0.8] } },
      'GET /api/music/peaks/search-1': { status: 200, body: { duration: 30, peaks: [0.1, 0.7] } },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="music"]').click();
    await card.locator('.clip__track').first().waitFor();
    assert.equal(await card.locator('.clip__track').count(), 10);
    await card.locator('.clip__music-all').click();
    assert.equal(await card.locator('.clip__track').count(), 11);
    await card.locator('.clip__track[data-track-id="chart-1"] .clip__track-play').click();
    await card.locator('.clip__track[data-track-id="chart-1"].is-playing').waitFor();
    await card.locator('.clip__track[data-track-id="chart-1"] .clip__track-play').click();
    await card.locator('.clip__track[data-track-id="chart-1"].is-playing').waitFor({ state: 'detached' });
    await card.locator('.clip__track[data-track-id="chart-1"] .clip__track-pick').click();
    await card.locator('.clip__music-pick:not([hidden])').waitFor();
    await card.locator('.clip__music-pick-name').waitFor();
    assert.equal(await card.locator('.clip__music-pick-name').textContent(), 'Mira — Chart 1');
    await card.locator('.clip__music-lane[data-state="ready"]').waitFor();
    const outGrip = card.locator('.clip__music-grip--r');
    const outBefore = Number(await outGrip.getAttribute('aria-valuenow'));
    await outGrip.focus();
    await outGrip.press('ArrowLeft');
    assert.equal(Number(await outGrip.getAttribute('aria-valuenow')), outBefore - 0.5,
      'React lane keeps keyboard trimming active');
    const gripBox = await outGrip.boundingBox();
    assert.ok(gripBox, 'fragment grip is visible');
    await page.mouse.move(gripBox.x + gripBox.width / 2, gripBox.y + gripBox.height / 2);
    await page.mouse.down();
    await page.mouse.move(gripBox.x + gripBox.width / 2 - 24, gripBox.y + gripBox.height / 2,
      { steps: 4 });
    await page.mouse.up();
    assert.ok(Number(await outGrip.getAttribute('aria-valuenow')) < outBefore - 0.5,
      'React lane keeps pointer trimming active');
    await card.locator('.clip__music-solo').click();
    assert.equal(await card.locator('.clip__music-solo').getAttribute('aria-pressed'), 'true');
    await card.locator('.clip__music-solo').click();
    assert.equal(await card.locator('.clip__music-solo').getAttribute('aria-pressed'), 'false');
    assert.equal(await card.locator('.clip__music-tiktok').getAttribute('href'), tracks[0].tiktok);
    assert.equal(await card.locator('[data-music-burn]').isChecked(), true);
    await card.locator('.clip__music-burn').click();
    assert.equal(await card.locator('[data-music-burn]').isChecked(), false);
    assert.equal(await card.locator('.clip__track[data-track-id="chart-1"] .clip__track-pick').getAttribute('aria-pressed'), 'true');
    await card.locator('[data-music="volume"]').fill('0.4');
    assert.equal(await card.locator('[data-music-out="volume"]').textContent(), '40%');
    assert.match(await card.locator('[data-music-out="app"]').textContent(), /40%/);
    await card.locator('.clip__music-q').fill('night');
    await card.locator('.clip__track[data-track-id="search-1"]').waitFor();
    assert.equal(await card.locator('.clip__track').count(), 1);
    await card.locator('.clip__track[data-track-id="search-1"] .clip__track-pick').click();
    assert.equal(await card.locator('[data-music="volume"]').inputValue(), '0.4');
    assert.equal(await card.locator('.clip__track[data-track-id="search-1"] .clip__track-pick').getAttribute('aria-pressed'), 'true');
    await card.locator('.clip__track[data-track-id="search-1"] .clip__track-pick').click();
    assert.equal(await card.locator('.clip__music-pick').isVisible(), false);
    const slowRequest = page.waitForRequest(request => request.url().includes('/api/music/search?q=slow'));
    await card.locator('.clip__music-q').fill('slow');
    await slowRequest;
    await card.locator('.clip__music-q').fill('soft');
    await card.locator('.clip__track[data-track-id="search-2"]').waitFor();
    await page.waitForTimeout(1550);
    assert.equal(await card.locator('.clip__track').count(), 1, 'older search result cannot replace a newer query');
    assert.equal(await card.locator('.clip__track').first().getAttribute('data-track-id'), 'search-2');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('footage selection controls persist layout and clear the preview', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'clip-editor-footage-job')
      .replaceAll('<uuid:2>', 'clip-editor-footage-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    reply.clips[0].vertical_url = '/files/clip-editor-footage-job/vertical.mp4';
    reply.clips[0].vertical_mode = 'split';
    reply.clips[0].color_grade = { brightness: 0.3, contrast: 1, saturation: 1, gamma: 1 };
    let ownDeleted = false;
    let linked = false;
    let uploaded = false;
    let footageLoads = 0;
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 200, body: { profiles: {}, bounds: {},
        color_grade: { defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }, bounds: {} } } },
      'POST /api/jobs': { status: 202, body: { job_id: 'clip-editor-footage-job' } },
      'GET /api/jobs/clip-editor-footage-job': { status: 200, body: reply },
      'GET /api/footage': () => (++footageLoads === 1 ? { status: 500, body: { detail: 'temporary outage' } }
        : { status: 200, body: { upload_mb: 500, links: true,
        items: [{ id: 'preset-1', title: 'Rain Loop', category: 'games', kind: 'preset',
          media_type: 'video', duration: 18, ready: true, has_audio: true },
        ...ownDeleted ? [] : [{ id: 'own-1', title: 'My Loop', category: 'own', kind: 'own',
          media_type: 'video', duration: 10, ready: true, has_audio: true }],
        ...linked ? [{ id: 'linked-1', title: 'Linked Loop', category: 'own', kind: 'own',
          media_type: 'video', duration: 10, ready: true, has_audio: true }] : [],
        ...uploaded ? [{ id: 'uploaded-1', title: 'Uploaded Loop', category: 'own', kind: 'own',
          media_type: 'video', duration: 10, ready: true, has_audio: true }] : []] } }),
      'DELETE /api/footage/own-1': () => { ownDeleted = true; return { status: 200, body: { ok: true } }; },
      'POST /api/footage/link': () => { linked = true; return { status: 201, body: { id: 'linked-1' } }; },
      'POST /api/footage/upload': () => { uploaded = true; return { status: 201, body: { id: 'uploaded-1' } }; },
    });
    const video = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: video }));
    await page.route('**/api/footage/preset-1/**', route => route.fulfill({ status: 200,
      contentType: route.request().url().endsWith('/thumb') ? 'image/png' : 'video/mp4',
      body: route.request().url().endsWith('/thumb')
        ? Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', 'base64')
        : video }));
    await page.route('**/api/footage/own-1/thumb', route => route.fulfill({ status: 200, contentType: 'image/png',
      body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', 'base64') }));
    await page.route('**/api/footage/{linked-1,uploaded-1}/**', route => route.fulfill({ status: 200,
      contentType: route.request().url().endsWith('/thumb') ? 'image/png' : 'video/mp4',
      body: route.request().url().endsWith('/thumb')
        ? Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', 'base64')
        : video }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="footage"]').click();
    await card.locator('.clip__foot-note.is-error').waitFor();
    await card.locator('.clip__foot-chip[data-cat="all"]').click();
    await card.locator('.clip__foot-tilebtn[data-foot-id="preset-1"]').click();
    await card.locator('.clip__foot-pick-name').waitFor();
    assert.equal(await card.locator('.clip__foot-pick-name').textContent(), 'Rain Loop');
    assert.equal(await card.locator('.clip__composite').count(), 1);
    try {
      await page.waitForFunction(() => {
        const player = document.querySelector('#clipStage .clip:not([hidden]) .clip__player');
        return !!player?.dataset.footBase && player.style.filter.includes('brightness(1.3)');
      }, null, { timeout: 3_000 });
    } catch (error) {
      const playerState = await card.locator('.clip__player').evaluate(player => ({
        src: player.getAttribute('src'), footBase: player.dataset.footBase, filter: player.style.filter,
      }));
      throw new Error(`Clean-base color was not active: ${JSON.stringify(playerState)}`, { cause: error });
    }
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__player')?.readyState >= 2);
    await card.locator('.clip__composite').evaluate(canvas => {
      const draw = CanvasRenderingContext2D.prototype.drawImage;
      CanvasRenderingContext2D.prototype.drawImage = function (...args) {
        if (this.canvas === canvas && args[0] === canvas.closest('.clip')?.querySelector('.clip__player')) {
          window.__footageGradeFilter = this.filter;
        }
        return draw.apply(this, args);
      };
    });
    await card.locator('.clip__player').evaluate(player => player.dispatchEvent(new Event('timeupdate')));
    await page.waitForFunction(() => window.__footageGradeFilter?.startsWith('brightness(1.300)'));
    const canvasFilterBeforeListChange = await page.evaluate(() => window.__footageGradeFilter);
    await page.locator('#clipStageClose').click();
    const neighboringTile = page.locator('#clipDeck .cliptile[data-server-key="uid-c2"]');
    await neighboringTile.hover();
    await neighboringTile.locator('.cliptile__act--delete').click();
    await page.locator('#clipToasts .cliptoast__undo').click();
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    assert.equal(await card.locator('.clip__player').evaluate(player => player.style.filter.includes('brightness(1.3)')), true,
      'rebuilding the deck keeps the clean-master color mode');
    assert.notEqual(await card.locator('.clip__player').getAttribute('data-foot-base'), null);
    await card.locator('.clip__player').evaluate(player => player.dispatchEvent(new Event('timeupdate')));
    assert.equal(await page.evaluate(() => window.__footageGradeFilter), canvasFilterBeforeListChange,
      'rebuilding the deck keeps the canvas clip band on the clean-master color');
    await card.locator('.clip__compplay').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage .clip:not([hidden]) .clip__player')?.paused);
    assert.equal(await card.locator('.clip__compplay').getAttribute('aria-label'), 'Пауза');
    await card.locator('.clip__compmute').click();
    assert.equal(await card.locator('.clip__player').evaluate(video => video.muted), true);
    await card.locator('.clip__composite').click({ position: { x: 20, y: 20 } });
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__player')?.paused);
    await card.locator('.clip__player').evaluate(player => player.dispatchEvent(new Event('timeupdate')));
    await page.waitForFunction(() => window.__footageGradeFilter?.startsWith('brightness(1.300)'));
    await card.locator('.clip__tab[data-tab="color"]').click();
    // The player is paused, so no media event or animation frame follows the
    // knob: the canvas must redraw from the color change itself.
    await card.locator('[data-grade="brightness"]').fill('0.2');
    await page.waitForFunction(() => window.__footageGradeFilter?.startsWith('brightness(1.200)'), null, { timeout: 3_000 });
    await card.locator('.clip__tab[data-tab="footage"]').click();
    await card.locator('.clip__foot-posbtn[data-position="top"]').click();
    assert.equal(await card.locator('.clip__foot-posbtn[data-position="top"]').getAttribute('aria-pressed'), 'true');
    await card.locator('[data-foot="share"]').fill('0.5');
    assert.equal(await card.locator('[data-foot-out="share"]').textContent(), '50%');
    const saved = await card.evaluate(element => localStorage.getItem(
      `peakclip:footage:${element.dataset.runId}:${element.dataset.candidate}`));
    assert.equal(JSON.parse(saved).pick.share, 0.5);
    await page.locator('#clipStageNext').click();
    await page.locator('#clipStagePrev').click();
    assert.equal(await card.locator('[data-foot="share"]').inputValue(), '0.5');
    assert.equal(await card.locator('.clip__foot-posbtn[data-position="top"]').getAttribute('aria-pressed'), 'true');
    assert.equal(await card.locator('.clip__preview-box').evaluate(box => box.classList.contains('has-footage')), true);
    await card.locator('.clip__foot-remove').click();
    assert.equal(await card.locator('.clip__foot-pick').isVisible(), false);
    assert.equal(await card.locator('.clip__preview-box').evaluate(box => box.classList.contains('has-footage')), false);
    assert.equal(await card.locator('.clip__composite').count(), 0);
    await card.locator('.clip__foot-chip[data-cat="own"]').click();
    await card.locator('.clip__foot-tilebtn[data-foot-id="own-1"]').waitFor();
    const deleteButton = card.locator('.clip__foot-del[data-foot-id="own-1"]');
    await deleteButton.click();
    assert.equal(state.seen.filter(request => request.method === 'DELETE').length, 0);
    await deleteButton.click();
    await page.waitForFunction(() => !document.querySelector('#clipStage .clip:not([hidden]) .clip__foot-del[data-foot-id="own-1"]'));
    assert.equal(state.seen.filter(request => request.path === '/api/footage/own-1' && request.method === 'DELETE').length, 1);
    assert.equal(await card.locator('.clip__foot-add').getAttribute('open'), '');
    await card.locator('.clip__foot-url').fill('https://youtu.be/test-clip');
    await card.locator('.clip__foot-linkbtn').click();
    await card.locator('.clip__foot-tilebtn[data-foot-id="linked-1"]').waitFor();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__foot-pick-name')?.textContent === 'Linked Loop');
    assert.equal(await card.locator('.clip__foot-url').inputValue(), '');
    assert.equal(state.seen.filter(request => request.path === '/api/footage/link' && request.method === 'POST').length, 1);
    await card.locator('.clip__foot-file').setInputFiles({ name: 'upload.mp4', mimeType: 'video/mp4', buffer: Buffer.from('video') });
    await card.locator('.clip__foot-tilebtn[data-foot-id="uploaded-1"]').waitFor();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__foot-pick-name')?.textContent === 'Uploaded Loop');
    assert.equal(state.seen.filter(request => request.path === '/api/footage/upload' && request.method === 'POST').length, 1);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

// A deletion waits five seconds for «Отменить». It belongs to the person who
// clicked it: after an account switch it must not reach the server with the
// new session, nor show that person a refusal about someone else's clip.
const deletionCases = {
  other: 'an account switch is dropped',
  same: 're-reading the same account still commits',
  inflight: 'an account switch while DELETE is in flight stays silent',
};
for (const [next, title] of Object.entries(deletionCases)) {
  test(`pending clip deletion after ${title}`, { timeout: 60_000 }, async t => {
    const playwright = playwrightModule();
    if (!playwright) { t.skip('Playwright не установлен'); return; }
    const site = await startSite();
    let browser;
    try {
      browser = await playwright.chromium.launch({ headless: true });
      const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
      const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
      const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'delete-job')
        .replaceAll('<uuid:2>', 'delete-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
      const authA = fixture('GET /api/auth/me', 'owner').response;
      const authB = { ...authA, body: { ...authA.body, email: 'b@example.com' } };
      const deleted = fixture('DELETE /api/jobs/{job_id}/clips/{key}', 'ok').response;
      const refused = fixture('DELETE /api/jobs/{job_id}/clips/{key}', 'unauthorized').response;
      let account = 'A', answerDelete;
      const deleteSent = new Promise(resolve => { answerDelete = resolve; });
      const state = await mockHome(page, site.base, {
        'GET /api/auth/me': () => account === 'A' ? authA : authB,
        'POST /api/jobs': { status: 202, body: { job_id: 'delete-job' } },
        'GET /api/jobs/delete-job': { status: 200, body: reply },
        'DELETE /api/jobs/delete-job/clips/uid-c1': next === 'inflight'
          ? () => new Promise(resolve => answerDelete(resolve)) : deleted,
      });
      await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
      await homeReady(page, state);
      await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
      await page.locator('input[name="mode"][value="clip"]').check({ force: true });
      await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
      for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
        await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
      }
      await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
      await page.locator('#startBtn').click();
      try {
        await page.waitForFunction(() => document.querySelector('#clipDeck.clipdeck--manage .cliptile[data-server-key="uid-c1"]'),
          null, { timeout: 10_000 });
      } catch (error) {
        throw new Error(`Deck is not manageable: ${JSON.stringify({ deck: await page.locator('#clipDeck')
          .getAttribute('class').catch(() => null), tiles: await page.locator('#clipDeck .cliptile').count(),
        seen: state.seen.map(r => r.method + ' ' + r.path), errors: state.errors, unexpected: state.unexpected })}`, { cause: error });
      }

      await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"] .cliptile__act--delete').click({ force: true });
      await page.waitForFunction(() => document.querySelector('.cliptoast__undo'));
      if (next === 'inflight') {
        const answer = await deleteSent;
        await page.evaluate(() => {
          window.__needAccount = 0;
          window.addEventListener('peakclip:need-account', () => { window.__needAccount += 1; });
        });
        account = 'B';
        await page.evaluate(async () => { await (await import('/src/useAccount.js')).refreshAccount(); });
        answer(refused);
        await page.waitForTimeout(1_000);
      } else {
        if (next === 'other') account = 'B';
        await page.evaluate(async () => { await (await import('/src/useAccount.js')).refreshAccount(); });
        await page.waitForTimeout(6_500);
      }

      const deletes = state.seen.filter(request => request.method === 'DELETE').length;
      if (next === 'other') {
        assert.equal(deletes, 0, 'deletion of the previous account never reaches the server');
        assert.equal(await page.locator('.cliptoast__undo').count(), 0);
        assert.equal(await page.locator('.cliptoast--error').count(), 0);
      } else if (next === 'inflight') {
        assert.equal(deletes, 1);
        assert.equal(await page.locator('.cliptoast--error').count(), 0, 'no refusal about the previous account clip');
        assert.equal(await page.locator('.cliptoast__undo').count(), 0);
        assert.equal(await page.evaluate(() => window.__needAccount), 0, 'no sign-in prompt for the new account');
      } else {
        assert.equal(deletes, 1);
        assert.equal(await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').count(), 0);
      }
      assert.deepEqual(state.errors, []);
      assert.deepEqual(state.unexpected, []);
    } finally {
      await browser?.close();
      await site.close();
    }
  });
}

// P08: the switch reply was lost (network drop, 5xx). The server may have
// switched anyway, so the page re-reads the run and shows the version that
// is actually active. It never repeats the switch on its own.
const lostSwitchCases = {
  switched: 'shows the version the server switched to',
  unchanged: 'reports the failure when the server kept the old version',
  unknown: 'says the result is unknown when the run cannot be re-read',
};
for (const [outcome, title] of Object.entries(lostSwitchCases)) {
  test(`lost version switch reply ${title}`, { timeout: 60_000 }, async t => {
    const playwright = playwrightModule();
    if (!playwright) { t.skip('Playwright не установлен'); return; }
    const site = await startSite();
    let browser;
    try {
      browser = await playwright.chromium.launch({ headless: true });
      const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
      const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
      const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'lost-switch-job')
        .replaceAll('<uuid:2>', 'lost-switch-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
      const baseStyle = { colour: '#FFFFFF', size: 1, outline: 4, shadow: 2, plate: false,
        plate_colour: '#000000', plate_alpha: 0.55, plate_radius: 16, position: 'center',
        duration: 2.5, mode: 'intro' };
      const bakedStyle = { ...baseStyle, colour: '#FF0000', size: 1.4, position: 'top' };
      const versions = [
        { id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true, title: 'Клип c1', title_off: false },
        { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: false, title: 'Версия два', title_off: false },
      ];
      reply.clips[0].versions = versions;
      reply.clips[0].active_version = 'v1';
      // What the server holds after the lost reply.
      const after = JSON.parse(JSON.stringify(reply));
      if (outcome === 'switched') {
        Object.assign(after.clips[0], {
          versions: versions.map(version => ({ ...version, active: version.version_id === 'v2' })),
          active_version: 'v2', title: 'Версия два', title_style: bakedStyle,
          url: '/files/lost-switch-job/title-v2.mp4',
        });
      }
      let switches = 0;
      let jobReads = 0;
      const state = await mockHome(page, site.base, {
        'GET /api/title-style': { status: 200, body: { profiles: { tiktok_classic: baseStyle }, bounds: {},
          base_size: { tiktok_classic: 108 } } },
        'POST /api/jobs': { status: 202, body: { job_id: 'lost-switch-job' } },
        'GET /api/jobs/lost-switch-job': () => {
          jobReads += 1;
          if (!switches) return { status: 200, body: reply };
          return outcome === 'unknown' ? { status: 503, body: { detail: 'busy' } } : { status: 200, body: after };
        },
        'POST /api/clips/switch-version': () => { switches += 1; return { abort: 'failed' }; },
      });
      await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
        body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
      await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
      await homeReady(page, state);
      await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
      await page.locator('input[name="mode"][value="clip"]').check({ force: true });
      await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
      for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
        await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
      }
      await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
      await page.locator('#startBtn').click();
      await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length >= 2, null, { timeout: 10_000 });
      await page.locator('#clipDeck .cliptile').first().click();
      await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
      const card = page.locator('#clipStage .clip:not([hidden])');
      const readsBefore = jobReads;
      await card.locator('.clip__ver[data-version-id="v2"]').click();
      await page.waitForFunction(() => {
        const status = document.querySelector('#clipStage .clip:not([hidden]) .clip__vers-status');
        return status && !status.classList.contains('is-busy');
      }, null, { timeout: 15_000 });
      const status = card.locator('.clip__vers-status');
      const active = () => card.locator('.clip__ver.is-active').getAttribute('data-version-id');

      assert.equal(switches, 1, 'the switch is never repeated automatically');
      assert.ok(jobReads > readsBefore, 'the run is re-read after the lost reply');
      if (outcome === 'switched') {
        assert.equal(await active(), 'v2');
        assert.equal(await status.evaluate(node => node.classList.contains('is-error')), false);
        assert.equal(await card.locator('.clip__title-input').inputValue(), 'Версия два');
        await card.locator('.clip__tab[data-tab="title"]').click();
        assert.equal(await card.locator('[data-knob="colour"]').inputValue(), '#ff0000');
      } else {
        assert.equal(await active(), 'v1');
        assert.equal(await status.evaluate(node => node.classList.contains('is-error')), true);
        assert.match(await status.textContent(), outcome === 'unknown'
          ? /Не удалось проверить результат/ : /Не удалось переключить/);
      }
      assert.deepEqual(state.errors, []);
      assert.deepEqual(state.unexpected, []);
    } finally {
      await browser?.close();
      await site.close();
    }
  });
}

// Two quick clicks on «Заменить» must send one replace: the guard used to
// learn about the replacement only from the first answer, so the second click
// went out too and came back as a 409 «Этот клип уже заменяется».
test('a double click on replace sends one request', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'replace-job')
      .replaceAll('<uuid:2>', 'replace-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const accepted = JSON.parse(JSON.stringify(fixture('POST /api/jobs/{job_id}/clips/{key}/replace', 'ok').response)
      .replaceAll('<uuid:2>', 'replace-ext').replaceAll('<op-id:1>', 'op-1'));
    let answer;
    const answered = new Promise(resolve => { answer = resolve; });
    let replaces = 0;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'replace-job' } },
      'GET /api/jobs/replace-job': { status: 200, body: reply },
      'POST /api/jobs/replace-job/clips/uid-c1/replace': () => { replaces += 1; return answered; },
    });
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#clipDeck.clipdeck--replace .cliptile[data-server-key="uid-c1"]'),
      null, { timeout: 10_000 });
    const swap = page.locator('#clipDeck .cliptile[data-server-key="uid-c1"] .cliptile__act--replace');
    await swap.click({ force: true });
    await swap.click({ force: true });
    await page.waitForTimeout(300);
    answer(accepted);
    await page.waitForFunction(() => document.querySelector('#clipDeck .cliptile--replacing[data-server-key="uid-c1"]'));
    assert.equal(replaces, 1);
    assert.equal(await page.locator('.cliptoast--error').count(), 0);
    assert.deepEqual(state.errors, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

// «+ Ещё клип»: accepted additions show as React placeholders at the end of the
// deck — queued first, then «Режу клип…» once the poll reports work started.
test('add placeholders follow the extension state in the deck', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'add-job')
      .replaceAll('<uuid:2>', 'add-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const accepted = JSON.parse(JSON.stringify(fixture('POST /api/jobs/{job_id}/clips', 'ok').response)
      .replaceAll('<uuid:2>', 'add-ext').replaceAll('<op-id:1>', 'op-1').replaceAll('<op-id:2>', 'op-2'));
    let added = false;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'add-job' } },
      'GET /api/jobs/add-job': () => ({ status: 200, body: added ? { ...reply, extension: {
        id: 'add-ext', status: 'running', ops: accepted.body.ops.map((op, index) => ({
          ...op, state: index === 0 ? 'working' : 'pending' })) } } : reply }),
      'POST /api/jobs/add-job/clips': () => { added = true; return accepted; },
    });
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#clipManageBar:not([hidden]) #clipAddBtn'),
      null, { timeout: 10_000 });
    await page.locator('#clipAddBtn').click();

    const placeholders = page.locator('#clipDeck .cliptile--pending');
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile--pending').length === 2);
    assert.deepEqual(await placeholders.evaluateAll(nodes => nodes.map(node => node.dataset.clipKey)), ['op-op-1', 'op-op-2']);
    assert.equal(await placeholders.first().getAttribute('aria-busy'), 'true');
    assert.equal(await placeholders.first().locator('.cliptile__name').textContent(), 'Ждёт очереди…');

    await page.waitForFunction(() => document.querySelector('#clipDeck .cliptile--pending.is-working'), null, { timeout: 10_000 });
    assert.equal(await page.locator('#clipDeck .cliptile--pending.is-working .cliptile__name').textContent(), 'Режу клип…');
    assert.equal(await placeholders.nth(1).locator('.cliptile__name').textContent(), 'Ждёт очереди…');
    assert.equal(await page.locator('#clipDeck .cliptile:last-child').getAttribute('data-clip-key'), 'op-op-2');
    assert.deepEqual(state.errors, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('a replaced card reads the new file links after an extension update', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'links-job')
      .replaceAll('<uuid:2>', 'links-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    reply.clips[0].vertical_url = null;
    reply.clips[0].title_profile = 'tiktok_classic';
    reply.clips[0].versions = [
      { id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true },
      { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: false },
    ];
    reply.clips[0].active_version = 'v1';
    const updated = structuredClone(reply);
    updated.clips[0].url = '/files/links-job/c1_v2.mp4';
    updated.clips[0].subtitle_url = '/files/links-job/c1_v2.ass';
    updated.clips[0].title_profile = 'editorial_serif';
    updated.clips[0].active_version = 'v2';
    updated.clips[0].versions = updated.clips[0].versions.map(version => ({
      ...version, active: version.version_id === 'v2',
    }));
    const accepted = JSON.parse(JSON.stringify(fixture('POST /api/jobs/{job_id}/clips', 'ok').response)
      .replaceAll('<uuid:2>', 'links-ext').replaceAll('<op-id:1>', 'links-op-1').replaceAll('<op-id:2>', 'links-op-2'));
    let added = false;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'links-job' } },
      'GET /api/jobs/links-job': () => ({ status: 200, body: added ? {
        ...updated, extension: { id: 'links-ext', status: 'done', ops: accepted.body.ops.map(op => ({
          ...op, state: 'done',
        })) },
      } : reply }),
      'POST /api/jobs/links-job/clips': () => { added = true; return accepted; },
      'POST /api/clips/rerender-title': { status: 400, body: { detail: 'test refusal' } },
    });
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#clipManageBar:not([hidden]) #clipAddBtn'),
      null, { timeout: 10_000 });
    const card = page.locator('#clipsList .clip[data-server-key="uid-c1"]');
    assert.notEqual(await card.locator('.clip__title-input').getAttribute('data-url'), updated.clips[0].url);
    assert.equal(await card.locator('.clip__ver.is-active').getAttribute('data-version-id'), 'v1');
    await page.locator('#clipAddBtn').click();
    await page.waitForFunction(() => document.querySelector('#clipsList .clip[data-server-key="uid-c1"] .clip__player')
      ?.getAttribute('src')?.includes('c1_v2.mp4'), null, { timeout: 15_000 });
    assert.equal(await card.locator('.clip__title-input').getAttribute('data-url'), updated.clips[0].url);
    assert.equal(await card.locator('.clip__title-input').getAttribute('data-orig-url'), updated.clips[0].url);
    assert.equal(await card.locator('.clip__title-input').getAttribute('data-sub'), updated.clips[0].subtitle_url);
    assert.equal(await card.locator('.clip__title-input').getAttribute('data-style'), updated.clips[0].title_profile);
    assert.equal(await card.locator('.clip__ver.is-active').getAttribute('data-version-id'), 'v2',
      'a fresh replacement uses the active version from its server snapshot');
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const burnRequest = page.waitForRequest(request => request.method() === 'POST' &&
      request.url().includes('/api/clips/rerender-title'));
    await card.locator('.clip__title-input').press('Control+Enter');
    const payload = (await burnRequest).postDataJSON();
    assert.equal(payload.clip_url, updated.clips[0].url);
    assert.equal(payload.title_profile, updated.clips[0].title_profile);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('history editor replaces a touched card when another job reuses its clip key', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const first = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'history-job-a')
      .replaceAll('<uuid:2>', 'history-run-a').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const second = structuredClone(first);
    second.run_id = 'history-run-b';
    second.clips[0].url = '/files/history-job-b/second.mp4';
    second.clips[0].title = 'Second job title';
    const state = await mockHome(page, site.base, {
      'GET /api/runs': { status: 200, body: { runs: [], total: 0 } },
      'GET /api/account/storage': { status: 200, body: { outputBytes: 0, cacheBytes: 0, freeBytes: 0 } },
      'GET /api/jobs/history-job-a': { status: 200, body: first },
      'GET /api/jobs/history-job-b': { status: 200, body: second },
    });
    await page.goto(`${site.base}/profile?tab=history`, { waitUntil: 'domcontentloaded' });
    await page.locator('#clipsList').waitFor({ state: 'attached' });
    await page.evaluate(async () => {
      const { initLegacy } = await import('/src/legacy.js');
      window.__historyEditor = initLegacy();
      await window.__historyEditor.openRunForEditing('history-job-a', 'c1');
    });
    const card = page.locator('#clipsList .clip[data-server-key="uid-c1"]');
    await card.locator('.clip__title-input').fill('Edited first job');
    assert.equal(await card.getAttribute('data-touched'), '1');
    await page.locator('#clipStageClose').click();
    await page.evaluate(() => window.__historyEditor.openRunForEditing('history-job-b', 'c1'));
    assert.equal(await card.locator('.clip__title-input').getAttribute('data-url'), second.clips[0].url);
    assert.equal(await card.locator('.clip__title-input').inputValue(), second.clips[0].title);
    assert.ok((await card.locator('.clip__player').getAttribute('src')).includes('second.mp4'));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

// «Свободные моменты» drawn by React from the captured /moments fixtures:
// add and replace remove the row, a failure shows the error line, and a 401
// closes the panel and asks to sign in.
test('free moments panel lists, adds, replaces and reports failures', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'moments-job')
      .replaceAll('<uuid:2>', 'moments-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const ops = (route, opId) => JSON.parse(JSON.stringify(fixture(route, 'ok_candidate').response)
      .replaceAll('<uuid:2>', 'moments-ext').replaceAll('<op-id:1>', opId));
    let momentsAnswer = 'ok';
    const bodies = [];
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'moments-job' } },
      'GET /api/jobs/moments-job': { status: 200, body: reply },
      'GET /api/jobs/moments-job/moments': () => fixture('GET /api/jobs/{job_id}/moments', momentsAnswer).response,
      'POST /api/jobs/moments-job/clips': request => {
        bodies.push(['add', request.postDataJSON()]);
        return ops('POST /api/jobs/{job_id}/clips', 'op-add');
      },
      'POST /api/jobs/moments-job/clips/uid-c2/replace': request => {
        bodies.push(['replace', request.postDataJSON()]);
        return ops('POST /api/jobs/{job_id}/clips/{key}/replace', 'op-rep');
      },
    });
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#clipManageBar:not([hidden]) #clipPickBtn:not([hidden])'),
      null, { timeout: 10_000 });

    const ids = () => page.locator('#clipMoments .clipmoment').evaluateAll(rows => rows.map(row => row.dataset.candidateId));
    await page.locator('#clipPickBtn').click();
    await page.waitForFunction(() => document.querySelectorAll('#clipMoments .clipmoment').length === 5);
    assert.equal(await page.locator('#clipPickBtn').getAttribute('aria-expanded'), 'true');
    assert.deepEqual(await ids(), ['c4', 'c5', 'c6', 'c7', 'c8']);
    assert.equal(await page.locator('#clipMoments .clipmoment').first().locator('.clipmoment__bar').evaluate(bar => bar.style.width), '100%');

    await page.locator('#clipMoments .clipmoment[data-candidate-id="c5"] .clipmoment__add').click();
    await page.waitForFunction(() => !document.querySelector('#clipMoments .clipmoment[data-candidate-id="c5"]'));
    const c6 = page.locator('#clipMoments .clipmoment[data-candidate-id="c6"]');
    await c6.locator('.clipmoment__replace').click();
    assert.equal(bodies.filter(([kind]) => kind === 'replace').length, 0, 'replace without a target asks for one');
    await c6.locator('.clipmoment__target').selectOption('uid-c2');
    await c6.locator('.clipmoment__replace').click();
    await page.waitForFunction(() => !document.querySelector('#clipMoments .clipmoment[data-candidate-id="c6"]'));
    assert.deepEqual(bodies, [['add', { candidate_id: 'c5' }], ['replace', { candidate_id: 'c6' }]]);
    assert.deepEqual(await ids(), ['c4', 'c7', 'c8']);

    await page.locator('#clipMoments .clipmoments__close').click();
    assert.equal(await page.locator('#clipMoments').isHidden(), true);
    assert.equal(await page.locator('#clipMoments').innerHTML(), '');
    momentsAnswer = 'comparison';
    await page.locator('#clipPickBtn').click();
    await page.waitForFunction(() => document.querySelector('#clipMoments .clipmoments__note--error'));

    await page.locator('#clipPickBtn').click();
    await page.evaluate(() => {
      window.__needAccount = 0;
      window.addEventListener('peakclip:need-account', () => { window.__needAccount += 1; });
    });
    momentsAnswer = 'unauthorized';
    await page.locator('#clipPickBtn').click();
    await page.waitForFunction(() => window.__needAccount === 1);
    assert.equal(await page.locator('#clipMoments').isHidden(), true);
    assert.deepEqual(state.errors, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

// Results header and deck around the tiles: the verdict facts, the chat/ML
// group headings of a two-top run, and the empty-deck line after every clip
// is deleted. Recorded on the innerHTML version before the React move.
test('verdict, group headings and the empty deck line', { timeout: 90_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'verdict-job')
      .replaceAll('<uuid:2>', 'verdict-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    // Synthetic two-top run: c1 is in both tops, c2 only in chat, c3 only in ML.
    reply.ranking_groups = { mode: 'chat_ml_union' };
    const ranks = { c1: [1, 2], c2: [2, null], c3: [null, 1] };
    reply.clips.forEach(clip => Object.assign(clip, {
      ranking_mode: 'chat_ml_union', chat_rank: ranks[clip.candidate_id][0], ml_rank: ranks[clip.candidate_id][1],
      vertical_url: `/files/verdict-job/${clip.uid}_vertical.mp4`, vertical_mode: 'crop',
      subtitle_lines: 3, subtitle_style: 'tiktok_classic', model_track: 'staged_v3', model_seen_vod: clip.uid === 'uid-c2',
    }));
    const deleted = fixture('DELETE /api/jobs/{job_id}/clips/{key}', 'ok').response;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'verdict-job' } },
      'GET /api/jobs/verdict-job': { status: 200, body: reply },
      ...Object.fromEntries(['uid-c1', 'uid-c2', 'uid-c3'].map(key => [`DELETE /api/jobs/verdict-job/clips/${key}`, deleted])),
    });
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 4, null, { timeout: 10_000 });

    const deck = await page.locator('#clipDeck > *').evaluateAll(nodes => nodes.map(node =>
      node.classList.contains('clips__group')
        ? ['group', node.querySelector('h3')?.textContent, node.querySelector('p')?.textContent]
        : ['tile', node.dataset.clipKey?.replace(/-[^-]+$/, ''), node.dataset.serverKey]));
    const verdict = await page.locator('#clipsVerdict > *').evaluateAll(nodes => nodes.map(node =>
      [node.className, node.querySelector('.vfact__k')?.textContent ?? null, node.querySelector('b')?.textContent ?? null]));
    if (process.env.DUMP_VERDICT) console.log(JSON.stringify({ deck, verdict }));
    assert.deepEqual(deck, [
      ['group', 'Топ-2 чата', 'Самые сильные пики реакции зрителей.'],
      ['tile', 'chat', 'uid-c1'], ['tile', 'chat', 'uid-c2'],
      ['group', 'Топ-2 ML', 'Модель пересортировала тот же пул моментов по их клиповому потенциалу.'],
      ['tile', 'ml', 'uid-c3'], ['tile', 'ml', 'uid-c1'],
    ]);
    assert.deepEqual(verdict, [
      ['vfact', 'Формат', '9:16'],
      ['vfact', 'Кадрирование', 'Кроп 9:16'],
      ['vfact', 'Субтитры', 'Классический'],
      ['vfact', 'Язык', 'RU'],
      ['vfact dev-only', 'Модель', 'graded v3'],
      ['vfact vfact--warn dev-only', null, 'училась на этой записи'],
    ]);
    assert.equal(await page.locator('#clipsCount').textContent(), '3');

    // Each click must hide its tile before the next layout shift; advance the
    // undo interval explicitly instead of waiting three real five-second timers.
    await page.clock.install();
    for (const key of ['uid-c1', 'uid-c2', 'uid-c3']) {
      const tile = page.locator(`#clipDeck .cliptile[data-server-key="${key}"]`).first();
      await tile.hover();
      await tile.locator('.cliptile__act--delete').click();
      try {
        await page.waitForFunction(key => !document.querySelector(`#clipDeck .cliptile[data-server-key="${key}"]`),
          key, { timeout: 3_000 });
      } catch (error) {
        const visible = await page.locator('#clipDeck .cliptile[data-server-key]').evaluateAll(nodes =>
          nodes.map(node => node.dataset.serverKey));
        throw new Error(`Click did not hide ${key}: ${JSON.stringify({ visible,
          deletes: state.seen.filter(request => request.method === 'DELETE'), errors: state.errors })}`, { cause: error });
      }
    }
    assert.equal(state.seen.filter(request => request.method === 'DELETE').length, 0,
      'DELETE waits for the undo interval');
    await page.clock.fastForward(5_001);
    try {
      await page.waitForFunction(() => document.querySelector('#clipDeck .clipdeck__empty'));
    } catch (error) {
      const visible = await page.evaluate(() => ({
        tiles: Array.from(document.querySelectorAll('#clipDeck .cliptile[data-server-key]'))
          .map(tile => tile.dataset.serverKey),
        groups: document.querySelectorAll('#clipDeck .clips__group').length,
        toasts: Array.from(document.querySelectorAll('.cliptoast')).map(toast => toast.textContent),
        count: document.querySelector('#clipsCount')?.textContent,
      }));
      throw new Error(`Empty deck did not appear: ${JSON.stringify({ visible,
        deletes: state.seen.filter(request => request.method === 'DELETE'), errors: state.errors })}`, { cause: error });
    }
    assert.equal(await page.locator('#clipDeck .clipdeck__empty').textContent(), 'Все клипы удалены');
    assert.equal(await page.locator('#clipDeck .clips__group').count(), 0);
    assert.equal(await page.locator('#clipsVerdict > *').count(), 0);
    assert.equal(await page.locator('#clipsCount').textContent(), '0');
    assert.deepEqual(state.errors, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

// Messages at the bottom: «Отменить» keeps the clip, the box follows the clip
// window (a modal dialog would cover it otherwise), a refusal shows as an
// error and hides itself. Recorded on the DOM-built messages before the React move.
test('clip messages: undo, placement in the clip window and refusal', { timeout: 90_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'toast-job')
      .replaceAll('<uuid:2>', 'toast-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const refused = fixture('DELETE /api/jobs/{job_id}/clips/{key}', 'render_pending').response;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'toast-job' } },
      'GET /api/jobs/toast-job': { status: 200, body: reply },
      'DELETE /api/jobs/toast-job/clips/uid-c2': refused,
    });
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#clipDeck.clipdeck--manage .cliptile[data-server-key="uid-c1"]'),
      null, { timeout: 10_000 });
    const where = () => page.evaluate(() => {
      const box = document.getElementById('clipToasts');
      return box ? `${box.parentElement?.tagName.toLowerCase()}#${box.parentElement?.id || ''}` : null;
    });
    const toasts = () => page.locator('#clipToasts .cliptoast').evaluateAll(nodes => nodes.map(node => ({
      cls: node.className, text: node.querySelector('.cliptoast__text')?.textContent,
      undo: node.querySelector('.cliptoast__undo')?.textContent ?? null,
      key: node.querySelector('.cliptoast__undo')?.dataset.undoKey ?? null,
      timer: node.querySelector('.cliptoast__timer')?.style.animationDuration ?? null,
    })));

    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"] .cliptile__act--delete').click({ force: true });
    assert.deepEqual(await toasts(), [{ cls: 'cliptoast', text: 'Клип удалён', undo: 'Отменить',
      key: 'toast-job:uid-c1', timer: '5000ms' }]);
    assert.equal(await where(), 'body#');
    assert.equal(await page.locator('#clipToasts').getAttribute('role'), 'status');
    assert.equal(await page.locator('#clipToasts').getAttribute('aria-live'), 'polite');
    await page.locator('#clipToasts .cliptoast__undo').click();
    assert.deepEqual(await toasts(), []);
    assert.equal(await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').count(), 1);

    await page.locator('#clipDeck .cliptile[data-server-key="uid-c2"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    assert.equal(await where(), 'dialog#clipStage');
    await page.locator('#clipStageDelete').click();
    assert.equal((await toasts()).length, 1);
    await page.keyboard.press('Escape');
    // The dialog drops `open` first; its close event, which moves the box back, comes next task.
    await page.waitForFunction(() => document.getElementById('clipToasts')?.parentElement === document.body,
      null, { timeout: 2_000 });

    await page.waitForFunction(() => document.querySelector('#clipToasts .cliptoast--error'), null, { timeout: 10_000 });
    const error = await toasts();
    assert.equal(error.length, 1);
    assert.equal(error[0].cls, 'cliptoast cliptoast--error');
    assert.equal(error[0].undo, null);
    assert.match(error[0].text, /перерисовывается|Перерисовка|рендер/i);
    assert.equal(await page.locator('#clipDeck .cliptile[data-server-key="uid-c2"]').count(), 1);
    await page.waitForFunction(() => !document.querySelector('#clipToasts .cliptoast'), null, { timeout: 9_000 });
    assert.deepEqual(state.errors, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

// The clip title is one text for both cards of a moment in a two-top run: typing
// in one card updates the other card, both tiles and the overlay; the typed
// title survives paging the clip window and goes into the burn request.
// Recorded on the DOM-held title before the title moved to a store.
test('clip title is shared by twin cards and goes into the burn request', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'title-job')
      .replaceAll('<uuid:2>', 'title-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    reply.ranking_groups = { mode: 'chat_ml_union' };
    const ranks = { c1: [1, 2], c2: [2, null], c3: [null, 1] };
    reply.clips.forEach(clip => Object.assign(clip, {
      ranking_mode: 'chat_ml_union', chat_rank: ranks[clip.candidate_id][0], ml_rank: ranks[clip.candidate_id][1],
    }));
    const titleProfile = { colour: '#ffffff', size: 1, outline: 4, shadow: 2, plate: false,
      plate_colour: '#000000', plate_alpha: 0.55, plate_radius: 16, position: 'center',
      duration: 2.5, mode: 'intro' };
    const burns = [];
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 200, body: { profiles: { tiktok_classic: titleProfile },
        bounds: {}, base_size: { tiktok_classic: 108 } } },
      'POST /api/jobs': { status: 202, body: { job_id: 'title-job' } },
      'GET /api/jobs/title-job': { status: 200, body: reply },
      'POST /api/clips/rerender-title': request => {
        burns.push(request.postDataJSON());
        return { status: 400, body: { detail: 'test refusal' } };
      },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 4, null, { timeout: 10_000 });

    const twins = () => page.locator('#clipsList .clip[data-server-key="uid-c1"]').evaluateAll(cards => cards.map(card => ({
      key: card.dataset.clipKey.replace(/-[^-]+$/, ''),
      value: card.querySelector('.clip__title-input')?.value,
      overlay: card.querySelector('.clip__title-overlay-text')?.textContent,
    })));
    const tileNames = () => page.locator('#clipDeck .cliptile[data-server-key="uid-c1"] .cliptile__name')
      .evaluateAll(names => names.map(name => name.textContent));

    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="title"]').click();
    await page.clock.install();
    await card.locator('[data-knob="duration"]').fill('2.5');
    await card.locator('[data-knob="colour"]').fill('#00ff00');
    await card.locator('.clip__pos button[data-pos="bottom"]').click();
    const twinLayers = () => page.locator('#clipsList .clip[data-server-key="uid-c1"] .clip__title-overlay')
      .evaluateAll(layers => layers.map(layer => ({
        colour: layer.style.getPropertyValue('--title-ink'),
        position: layer.dataset.position,
        off: layer.classList.contains('is-off'),
      })));
    assert.deepEqual(await twinLayers(), [
      { colour: '#00ff00', position: 'bottom', off: false },
      { colour: '#00ff00', position: 'bottom', off: false },
    ]);
    const overlay = card.locator('.clip__title-overlay');
    assert.equal(await overlay.evaluate(layer => layer.classList.contains('is-hidden')), false);
    await card.locator('.clip__player').evaluate(video => {
      let time = 0;
      let paused = false;
      Object.defineProperty(video, 'currentTime', { configurable: true, get: () => time });
      Object.defineProperty(video, 'paused', { configurable: true, get: () => paused });
      window.__titleClock = {
        pause: () => { paused = true; video.dispatchEvent(new Event('pause')) },
        play: () => { paused = false },
      };
      setInterval(() => {
        if (!paused) time += 0.5;
        video.dispatchEvent(new Event('timeupdate'));
      }, 500);
    });
    await page.clock.runFor(2000);
    assert.equal(await overlay.evaluate(layer => layer.classList.contains('is-hidden')), false);
    await page.clock.runFor(1000);
    assert.equal(await overlay.evaluate(layer => layer.classList.contains('is-hidden')), true);
    await page.evaluate(() => window.__titleClock.pause());
    assert.equal(await overlay.evaluate(layer => layer.classList.contains('is-hidden')), false);
    await card.locator('.clip__mode button[data-mode="static"]').click();
    await page.evaluate(() => window.__titleClock.play());
    await page.clock.runFor(3000);
    assert.equal(await overlay.evaluate(layer => layer.classList.contains('is-hidden')), false);
    await card.locator('[data-tab-clear="title"]').click();
    assert.deepEqual((await twinLayers()).map(layer => layer.off), [true, true]);
    await card.locator('[data-title-return]').click();
    assert.deepEqual((await twinLayers()).map(layer => layer.off), [false, false]);
    await card.locator('.clip__mode button[data-mode="intro"]').click();
    await page.clock.runFor(500);
    assert.equal(await overlay.evaluate(layer => layer.classList.contains('is-hidden')), true);
    // Advance to a future browser time, then freeze it. A host-side Date can
    // lag behind the clock after runFor and makes pauseAt reject a past time.
    await page.clock.pauseAt(new Date(await page.evaluate(() => Date.now() + 30_000)));
    await card.locator('.clip__title-input').fill('Общее имя');
    await page.locator('#clipStage .clip:not([hidden]) .clip__title-overlay:not(.is-hidden)')
      .waitFor({ timeout: 5_000 });
    // Карточка-пара, её наложение и плитки перерисовывает React по подписке на
    // хранилища — ждём их, а не читаем в тот же миг после ввода.
    await page.waitForFunction(() => {
      const cards = Array.from(document.querySelectorAll('#clipsList .clip[data-server-key="uid-c1"]'));
      const tiles = Array.from(document.querySelectorAll('#clipDeck .cliptile[data-server-key="uid-c1"] .cliptile__name'));
      return cards.length === 2 && cards.every(node => node.querySelector('.clip__title-input')?.value === 'Общее имя'
          && node.querySelector('.clip__title-overlay-text')?.textContent === 'ОБЩЕЕ ИМЯ')
        && tiles.length === 2 && tiles.every(name => name.textContent === 'Общее имя');
    }, null, { timeout: 5_000 });
    assert.deepEqual(await twins(), [
      { key: 'chat', value: 'Общее имя', overlay: 'ОБЩЕЕ ИМЯ' },
      { key: 'ml', value: 'Общее имя', overlay: 'ОБЩЕЕ ИМЯ' },
    ]);
    assert.deepEqual(await tileNames(), ['Общее имя', 'Общее имя']);

    await page.locator('#clipStageNext').click();
    await page.locator('#clipStagePrev').click();
    assert.equal(await card.locator('.clip__title-input').inputValue(), 'Общее имя');

    const burnRequest = page.waitForRequest(request => request.method() === 'POST' &&
      request.url().includes('/api/clips/rerender-title'));
    await card.locator('.clip__title-input').press('Control+Enter');
    const burnPayload = (await burnRequest).postDataJSON();
    assert.equal(burnPayload.new_title, 'Общее имя');
    assert.equal(burnPayload.title_style.colour, '#00ff00');
    assert.equal(burnPayload.title_style.position, 'bottom');
    await page.waitForFunction(() => /test refusal/.test(document.querySelector('#clipStage .clip:not([hidden]) .clip__title-status')?.textContent || ''));
    assert.equal(burns.length, 1);
    assert.deepEqual(state.errors, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('late title-style metadata updates an existing clip overlay and controls', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  let releaseMeta;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'late-style-job')
      .replaceAll('<uuid:2>', 'late-style-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const running = { ...reply, status: 'running' };
    const metaGate = new Promise(resolve => { releaseMeta = resolve; });
    let finishRun = false;
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': async () => {
        await metaGate;
        return { status: 200, body: {
          profiles: { tiktok_classic: { colour: '#ffffff', size: 1, outline: 4, shadow: 2,
            plate: false, plate_colour: '#000000', plate_alpha: 0.55, plate_radius: 16,
            position: 'center', duration: 2.5, mode: 'intro' } },
          base_size: { tiktok_classic: 200 }, em_scales: { tiktok_classic: 0.5 }, bounds: {},
        } };
      },
      'POST /api/jobs': { status: 202, body: { job_id: 'late-style-job' } },
      'GET /api/jobs/late-style-job': () => ({ status: 200, body: finishRun ? reply : running }),
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    const firstCard = page.locator('#clipsList .clip').first();
    await firstCard.waitFor({ state: 'attached' });
    await firstCard.evaluate(card => { window.__lateStyleCard = card; });
    await firstCard.locator('.clip__player').evaluate(player => { window.__lateStylePlayer = player; });
    assert.equal(await firstCard.locator('.clip__panel[data-tab="title"] input[data-knob="colour"]').count(), 0,
      'the early card has no title controls before metadata');
    assert.equal(await firstCard.locator('.clip__title-overlay')
      .evaluate(layer => layer.style.getPropertyValue('--title-size')), '');

    const metaResponse = page.waitForResponse(response => response.url().endsWith('/api/title-style'));
    releaseMeta();
    await metaResponse;
    // The response event precedes the app's promise callback. Finish the run
    // only after the metadata has reached its store, so this tests a retained card.
    await page.waitForFunction(async () => {
      const { titleStyleMetaStore } = await import('/src/features/clip-editor/titleStyleMetaStore.ts');
      return titleStyleMetaStore.getSnapshot()?.base_size?.tiktok_classic === 200;
    });
    await firstCard.locator('.clip__panel[data-tab="title"] input[data-knob="colour"]')
      .waitFor({ state: 'attached', timeout: 3_000 });
    const doneResponse = page.waitForResponse(async response =>
      response.url().includes('/api/jobs/late-style-job') && (await response.json()).status === 'done');
    finishRun = true;
    await doneResponse;
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    assert.equal(await firstCard.evaluate(card => card === window.__lateStyleCard), true,
      'the same media node must survive the later server list');
    assert.equal(await firstCard.locator('.clip__player').evaluate(player => player === window.__lateStylePlayer), true,
      'the playing video element must survive the late title controls');
    try {
      await page.waitForFunction(() => {
        const card = document.querySelector('#clipsList .clip');
        const layer = card?.querySelector('.clip__title-overlay');
        const width = card?.querySelector('.clip__player')?.getBoundingClientRect().width;
        return width > 1 && layer?.style.getPropertyValue('--title-line') === '2.000'
          && layer.style.getPropertyValue('--title-size') === `${(100 * width / 1080).toFixed(2)}px`;
      }, null, { timeout: 3_000 });
    } catch (error) {
      const view = await firstCard.evaluate(card => ({
        width: card.querySelector('.clip__player')?.getBoundingClientRect().width,
        line: card.querySelector('.clip__title-overlay')?.style.getPropertyValue('--title-line'),
        size: card.querySelector('.clip__title-overlay')?.style.getPropertyValue('--title-size'),
      }));
      throw new Error(`Late title style did not reach the mounted layer: ${JSON.stringify(view)}`, { cause: error });
    }
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    releaseMeta?.();
    await browser?.close();
    await site.close();
  }
});

test('title panel explains failed style metadata instead of going blank', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'missing-style-job')
      .replaceAll('<uuid:2>', 'missing-style-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 500, body: { detail: 'unavailable' } },
      'POST /api/jobs': { status: 202, body: { job_id: 'missing-style-job' } },
      'GET /api/jobs/missing-style-job': { status: 200, body: reply },
    });
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.locator('#clipDeck .cliptile').first().click();
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="title"]').click();
    await card.locator('.clip__panel[data-tab="title"] .clip__panel-empty')
      .getByText(/Настройки не загрузились|Settings.*load/i).waitFor({ timeout: 3_000 });
  } finally {
    await browser?.close();
    await site.close();
  }
});

// Recorded before replacing the imperative refreshPresetLists fan-out.
test('title presets stay in sync across the chat/ml pair and all open panels', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'presets-job')
      .replaceAll('<uuid:2>', 'presets-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    reply.ranking_groups = { mode: 'chat_ml_union' };
    const ranks = { c1: [1, 2], c2: [2, null], c3: [null, 1] };
    reply.clips.forEach(clip => Object.assign(clip, {
      ranking_mode: 'chat_ml_union', chat_rank: ranks[clip.candidate_id][0], ml_rank: ranks[clip.candidate_id][1],
    }));
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 200, body: { profiles: { tiktok_classic: {
        colour: '#ffffff', size: 1, outline: 4, shadow: 2, plate: false,
        plate_colour: '#000000', plate_alpha: 0.55, plate_radius: 16, position: 'center',
        duration: 2.5, mode: 'intro',
      } }, bounds: {}, base_size: { tiktok_classic: 108 } } },
      'POST /api/jobs': { status: 202, body: { job_id: 'presets-job' } },
      'GET /api/jobs/presets-job': { status: 200, body: reply },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 4, null, { timeout: 10_000 });
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="title"]').click();
    const presetNames = () => page.locator('#clipsList .clip .clip__preset-list')
      .evaluateAll(lists => lists.map(list => Array.from(list.querySelectorAll('.clip__preset-apply'))
        .map(button => button.textContent.trim())));
    assert.deepEqual(await presetNames(), [[], [], [], []]);

    await card.locator('[data-knob="colour"]').fill('#00ff00');
    await card.locator('.clip__preset-name').fill('Общий зелёный');
    await card.locator('.clip__preset-save-btn').click();
    await page.waitForFunction(() => {
      const lists = Array.from(document.querySelectorAll('#clipsList .clip .clip__preset-list'));
      return lists.length === 4 && lists.every(list => list.querySelector('.clip__preset-apply')?.textContent.trim() === 'Общий зелёный');
    });
    assert.deepEqual(await presetNames(), Array.from({ length: 4 }, () => ['Общий зелёный']),
      'пресет появился в каждой панели, включая обе карточки пары');

    await card.locator('[data-knob="colour"]').fill('#0000ff');
    await card.locator('.clip__preset-apply').click();
    await page.waitForFunction(() => {
      const layers = Array.from(document.querySelectorAll('#clipsList .clip[data-server-key="uid-c1"] .clip__title-overlay'));
      return layers.length === 2 && layers.every(layer => layer.style.getPropertyValue('--title-ink') === '#00ff00');
    });
    assert.equal(await card.locator('[data-knob="colour"]').inputValue(), '#00ff00');
    await card.locator('.clip__preset-del').click();
    await page.waitForFunction(() => Array.from(document.querySelectorAll('#clipsList .clip .clip__preset-list'))
      .every(list => list.querySelectorAll('.clip__preset-apply').length === 0));
    assert.deepEqual(await presetNames(), [[], [], [], []], 'удаление обновило каждую панель');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

// Record the profile field used by the existing input projection before moving it to a card store.
test('title profile from the clip reaches the burn request', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'profile-job')
      .replaceAll('<uuid:2>', 'profile-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    reply.clips[0].title_profile = 'editorial_serif';
    reply.clips[0].subtitle_style = 'tiktok_classic';
    const burns = [];
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 200, body: { profiles: {
        editorial_serif: { colour: '#123456', size: 1, outline: 4, shadow: 2, plate: false,
          plate_colour: '#000000', plate_alpha: 0.55, plate_radius: 16, position: 'center',
          duration: 2.5, mode: 'intro' },
      }, bounds: {}, base_size: { editorial_serif: 108 } } },
      'POST /api/jobs': { status: 202, body: { job_id: 'profile-job' } },
      'GET /api/jobs/profile-job': { status: 200, body: reply },
      'POST /api/clips/rerender-title': request => {
        burns.push(request.postDataJSON());
        return { status: 400, body: { detail: 'test refusal' } };
      },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await page.goto(`${site.base}/?runForm=legacy`, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 3, null, { timeout: 10_000 });
    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    assert.equal(await card.locator('.clip__title-input').getAttribute('data-style'), 'editorial_serif');
    const burnRequest = page.waitForRequest(request => request.method() === 'POST'
      && request.url().includes('/api/clips/rerender-title'));
    const burnResponse = page.waitForResponse(response => response.request().method() === 'POST'
      && response.url().includes('/api/clips/rerender-title'));
    await card.locator('.clip__title-input').press('Control+Enter');
    const payload = (await burnRequest).postDataJSON();
    await burnResponse;
    assert.equal(payload.title_profile, 'editorial_serif');
    assert.equal(payload.subtitle_style, 'editorial_serif');
    assert.equal(burns.length, 1);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});
