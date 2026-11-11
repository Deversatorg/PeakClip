// Этап 5.6.5д: сохранённая карточка получает новый снимок прогона, не теряя
// набранное название, узел video и его позицию. Сначала записано на bc1d899,
// где шапка обновляется островом, а пропы панелей ещё остаются первоначальными.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));
const LOOKS = [['resolution', '720p'], ['vertical', 'off']];

function finishedRun() {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'refresh-job')
    .replaceAll('<uuid:2>', 'refresh-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  reply.ranking_groups = { mode: 'chat_ml_union' };
  reply.clips.forEach((clip, index) => Object.assign(clip, {
    ranking_mode: 'chat_ml_union', chat_rank: index < 2 ? index + 1 : null,
    ml_rank: index === 2 ? 1 : null,
  }));
  return reply;
}

function changedRun(original) {
  const reply = structuredClone(original);
  reply.status = 'done';
  reply.progress.percent = 100;
  reply.clips = reply.clips.filter(clip => clip.candidate_id !== 'c1');
  const c2 = reply.clips.find(clip => clip.candidate_id === 'c2');
  Object.assign(c2, {
    chat_rank: 1, ml_rank: 2, duration_s: 22,
    run_id: 'other-run',
    vertical_url: '/files/refresh-job/c2-vertical.mp4', vertical_mode: 'crop',
    files: { horizontal: 'c2-wide', vertical: 'c2-vertical' },
    subtitle_warning: 'Речи в новом файле нет', description: 'Новое описание второго клипа',
    rating: { grade: 2, reasons: [], note: '' },
  });
  return reply;
}

const inspect = page => page.evaluate(() => {
  const card = document.querySelector('#clipsList .clip[data-server-key="uid-c2"]');
  const text = selector => card.querySelector(selector)?.textContent.replace(/\s+/g, ' ').trim() ?? null;
  const player = card.querySelector('.clip__player');
  return {
    cardKept: card.dataset.reviewCard === 'same',
    videoKept: player.dataset.reviewVideo === 'same',
    title: card.querySelector('.clip__title-input')?.value ?? null,
    rank: text('.clip__rank'),
    rankLabel: card.querySelector('.clip__rank')?.getAttribute('aria-label') ?? null,
    hero: card.classList.contains('clip--hero'),
    crown: text('.clip__crown'),
    twin: text('.clip__twin'),
    facts: text('.clip__facts'),
    warning: text('.clip__tag.clip__warn'),
    description: text('.clip__desc-text'),
    files: [...card.querySelectorAll('.clip__files a')].map(a => [a.textContent, a.getAttribute('href')]),
    vote: card.querySelector('.cvote__btn[data-grade="2"]')?.getAttribute('aria-pressed') ?? null,
    titleSeconds: card.querySelector('.clip__title-mount')?.dataset.clipSeconds ?? null,
    musicSeconds: card.querySelector('.clip__music')?.dataset.duration ?? null,
    footageVertical: card.querySelector('.clip__footpanel')?.dataset.vertical ?? null,
    orientation: card.classList.contains('clip--v') ? 'v' : 'h',
    playerOrientation: player.classList.contains('clip__player--v') ? 'v' : 'h',
    previewOrientation: card.querySelector('.clip__preview-box')?.classList.contains('clip__preview-box--v') ? 'v' : 'h',
    playerSrc: new URL(player.src).pathname,
    playerFileId: player.dataset.fileId || '',
    titleVerticalUrl: card.querySelector('.clip__title-input')?.dataset.vurl ?? null,
    inputRunId: card.querySelector('.clip__title-input')?.dataset.runId ?? null,
    cardRunId: card.dataset.runId,
    exportFormat: card.querySelector('.clip__export-mount')?.dataset.fmt ?? null,
    noVerticalNotice: text('.clip__footpanel .clip__panel-empty'),
    subsTab: !!card.querySelector('.clip__tab[data-tab="subs"]'),
  };
});

test('a locally edited card follows a later server snapshot without replacing the video', { timeout: 120_000 }, async t => {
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
    const initial = finishedRun();
    initial.status = 'running';
    initial.progress.percent = 72;
    let runReply = initial;
    const burns = [];
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'refresh-job' } },
      'GET /api/jobs/refresh-job': () => ({ status: 200, body: runReply }),
      'POST /api/clips/rerender-title': request => {
        burns.push(request.postDataJSON());
        return { status: 400, body: { detail: 'test refusal' } };
      },
      'GET /api/title-style': { status: 200, body: {
        profiles: { tiktok_classic: { size: 1, duration: 2.5, mode: 'intro' } },
        bounds: {}, base_size: { tiktok_classic: 108 },
        color_grade: { defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }, bounds: {} },
      } },
    });
    await page.route('**/api/footage/preset-1/thumb', route => route.fulfill({ status: 200,
      contentType: 'image/png', body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScL9WQAAAABJRU5ErkJggg==', 'base64') }));
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelectorAll('#clipsList .clip').length === 3
      && document.querySelector('#clipsList .clip[data-server-key="uid-c2"] .clip__title-input'),
    null, { timeout: 15_000 });
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c2"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipsList .clip[data-server-key="uid-c2"]');
    await card.locator('.clip__title-input').fill('Локальная правка названия');
    await page.evaluate(() => {
      const card = document.querySelector('#clipsList .clip[data-server-key="uid-c2"]');
      card.dataset.reviewCard = 'same';
      card.querySelector('.clip__player').dataset.reviewVideo = 'same';
    });

    const changed = changedRun(initial);
    runReply = changed;
    await page.evaluate(async () => {
      const { runStore } = await import('/src/features/run/runStore.ts');
      await runStore.tick();
    });
    await page.waitForFunction(() => document.querySelector('#clipsList .clip[data-server-key="uid-c2"] .clip__rank')
      ?.textContent === '#1' && document.querySelectorAll('#clipsList .clip').length === 3,
    null, { timeout: 15_000 });
    const snapshot = await inspect(page);
    if (process.env.DUMP_CARD_REFRESH) fs.writeFileSync(process.env.DUMP_CARD_REFRESH, JSON.stringify(snapshot, null, 2));
    else assert.deepEqual(snapshot, EXPECTED);
    await page.evaluate(async () => {
      const { footageSelectionStore } = await import('/src/features/clip-editor/footageSelectionStore.ts');
      const key = document.querySelector('#clipsList .clip[data-server-key="uid-c2"]').dataset.clipKey;
      footageSelectionStore.setPick(key, { id: 'preset-1', title: 'Test footage', position: 'bottom',
        share: 0.45, focus: 0.5, start: 0, volume: 0, scale: 1, ready: true });
    });
    const sent = page.waitForResponse(response => response.request().method() === 'POST'
      && response.url().includes('/api/clips/rerender-title'));
    await card.first().locator('.clip__title-input').press('Control+Enter');
    await sent;
    assert.equal(burns.length, 1);
    assert.notEqual(burns[0].footage, null, 'a player upgraded to vertical can burn vertical footage');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await closeBrowserSite(browser, site);
  }
});

// Три записи DUMP_CARD_REFRESH на bc1d899 совпали байт в байт. В них панели
// остались на старых 30 секундах без вертикали и субтитров. Ниже требуемый
// результат после исправления: эта проверка красная на старом коде.
const EXPECTED = {
  cardKept: true, videoKept: true, title: 'Локальная правка названия',
  rank: '#1', rankLabel: 'Чат, Место 1', hero: true,
  crown: 'Сильнейший сигнал зрителей', twin: 'Также в топе ML · #2',
  facts: '0:10:00 в исходнике22 с', warning: 'Речи в новом файле нет',
  description: 'Новое описание второго клипа',
  files: [
    ['16:9', '/files/refresh-job/clip_2_0-02-00_%D0%9A%D0%BB%D0%B8%D0%BF%20c2.mp4'],
    ['Субтитры', '/files/refresh-job/clip_2_0-02-00_%D0%9A%D0%BB%D0%B8%D0%BF%20c2.ass'],
  ],
  vote: 'true', titleSeconds: '22', musicSeconds: '22', footageVertical: '1', subsTab: true,
  orientation: 'v', playerOrientation: 'v', previewOrientation: 'v',
  playerSrc: '/files/refresh-job/c2-vertical.mp4', playerFileId: 'c2-vertical',
  titleVerticalUrl: '/files/refresh-job/c2-vertical.mp4', exportFormat: '9:16',
  inputRunId: 'refresh-run', cardRunId: 'refresh-run',
  noVerticalNotice: null,
};
