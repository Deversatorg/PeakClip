// Этап 5, порция 5.6.4: кадр 9:16 — запрос перерендера, ответ на карточке и
// кегль заголовка по ширине плеера. Сценарий записан на старом коде
// (legacy.js держит rerenderSingleFraming, applyFramingResult и
// watchFrameWidth) до выноса.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const LOOKS = [['resolution', '720p'], ['vertical', 'off']];
const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));

// Оформление заголовка и цветокор: без них нет кегля превью и цвета в запросе.
const STYLE_META = {
  profiles: { tiktok_classic: { colour: '#FFFFFF', size: 1, outline: 4, shadow: 2, plate: false,
    plate_colour: '#000000', plate_alpha: 0.55, plate_radius: 16, position: 'center', duration: 2.5, mode: 'intro' } },
  bounds: {}, base_size: { tiktok_classic: 108 },
  color_grade: { defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }, bounds: {} },
};

function finishedRun() {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  return JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'fr-job')
    .replaceAll('<uuid:2>', 'fr-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
}

const rendered = (version, template) => ({
  ok: true, version_id: version, active_version: version, mode: template, template,
  vertical_url: `/files/fr-job/c1_vertical.${version}.mp4`,
  versions: [
    { id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: false, title: 'Клип c1' },
    { id: version, version_id: version, n: 2, kind: 'framing', active: true, title: 'Клип c1' },
  ],
});

// DUMP_FRAME=1 записывает факты вместо сверки — так сняты ожидания ниже.
const recorded = {};
const check = (name, actual) => {
  if (process.env.DUMP_FRAME) recorded[name] = actual;
  else assert.deepEqual(actual, EXPECTED[name], name);
};

// Что видно у открытого клипа: панель кадра, версии, файлы и кегль заголовка.
const view = page => page.evaluate(() => {
  const card = document.querySelector('#clipStage .clip:not([hidden])');
  const status = card.querySelector('.clip__framing-status');
  const overlay = card.querySelector('.clip__title-overlay');
  const player = card.querySelector('.clip__player');
  const input = card.querySelector('.clip__title-input');
  return {
    status: status && { text: status.textContent, className: status.className },
    badge: card.querySelector('[data-framing-badge]')?.textContent ?? null,
    mode: card.querySelector('.clip__framing-mode-btn[aria-pressed="true"]')?.dataset.mode ?? null,
    button: card.querySelector('.btn--rerender-framing')?.disabled ?? null,
    active: card.querySelector('.clip__ver.is-active')?.dataset.versionId ?? null,
    versions: [...card.querySelectorAll('.clip__ver')].map(el => el.dataset.versionId),
    player: player && new URL(player.getAttribute('src'), location.href).pathname,
    links: input && { url: input.dataset.url || null, vurl: input.dataset.vurl || null },
    titleSize: overlay?.style.getPropertyValue('--title-size') || null,
    playerWidth: player ? Math.round(player.getBoundingClientRect().width) : null,
  };
});

test('frame render: request, busy, result on the card, queue refusal and title size by width', { timeout: 150_000 }, async t => {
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
    // Ответы кадра по очереди; 'hold' — придержать первый ответ до release.
    const answers = [];
    const payloads = [];
    let release = null;
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 200, body: STYLE_META },
      'POST /api/jobs': { status: 202, body: { job_id: 'fr-job' } },
      'GET /api/jobs/fr-job': { status: 200, body: finishedRun() },
      'POST /api/clips/rerender-framing': async request => {
        payloads.push(request.postDataJSON());
        const next = answers.shift();
        if (next && next.hold) {
          await new Promise(resolve => { release = resolve; });
          return next.reply;
        }
        return next;
      },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '100%'
      && document.querySelectorAll('#clipDeck .cliptile').length === 3, null, { timeout: 15_000 });
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    // Кегль задан долей ширины плеера; ждём, пока он сойдётся с шириной.
    let ratio = null;
    // from — ширина до смены окна: ждём новую ширину, а не старый кегль.
    const sized = async (from = null) => {
      const handle = await page.waitForFunction(([expected, from]) => {
        const card = document.querySelector('#clipStage .clip:not([hidden])');
        const width = card.querySelector('.clip__player')?.getBoundingClientRect().width;
        const size = parseFloat(card.querySelector('.clip__title-overlay')?.style.getPropertyValue('--title-size'));
        if (!(width > 1) || !(size > 0) || (from !== null && Math.abs(width - from) < 2)) return false;
        return expected === null || Math.abs(size / width - expected) < 0.0005 ? size / width : false;
      }, [ratio, from], { timeout: 15_000 });
      ratio = await handle.jsonValue();
    };
    await sized();
    await card.locator('.clip__tab[data-tab="frame"]').click();
    check('opened', await view(page));

    // Кегль заголовка ведётся от ширины плеера: окно уже — кегль меньше, и обратно.
    await page.setViewportSize({ width: 900, height: 900 });
    await sized(638);
    check('narrow', await view(page));
    await page.setViewportSize({ width: 1365, height: 900 });
    await sized(422);
    check('wide again', await view(page));

    // Перерендер в выбранном режиме: пока сервер думает — «Рендер…», кнопка выключена.
    await card.locator('.clip__framing-mode-btn[data-mode="blur"]').click();
    answers.push({ hold: true, reply: { status: 200, body: rendered('v2', 'blur') } });
    await card.locator('.btn--rerender-framing').click();
    for (let i = 0; !release && i < 500; i++) await new Promise(resolve => setTimeout(resolve, 20));
    await card.locator('.clip__framing-status.is-busy').waitFor();
    check('rendering', await view(page));
    release(); release = null;
    await card.locator('.clip__framing-status.is-success').waitFor();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__ver.is-active')?.dataset.versionId === 'v2');
    await sized();
    check('rendered', await view(page));
    check('payload blur', payloads[0]);

    // Очередь заполнена — отказ своими словами, версия остаётся прежней.
    answers.push({ status: 503, body: { detail: 'render_queue_full' } });
    await card.locator('.clip__framing-mode-btn[data-mode="smart"]').click();
    await card.locator('.btn--rerender-framing').click();
    await page.waitForFunction(() => {
      const card = document.querySelector('#clipStage .clip:not([hidden])');
      return card.querySelector('.clip__framing-status.is-error, .clip__framing-status.is-refusal')
        && !card.querySelector('.btn--rerender-framing').disabled;
    }, null, { timeout: 15_000 });
    check('queue full', await view(page));
    check('payload smart', payloads[1]);

    if (process.env.DUMP_FRAME) console.log('RECORDED ' + JSON.stringify(recorded) + ' ERRORS ' + JSON.stringify(state.errors));
    assert.equal(payloads.length, 2);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await closeBrowserSite(browser, site);
  }
});

// Записано на старом коде (legacy.js держит rerenderSingleFraming,
// applyFramingResult и watchFrameWidth), этап 5, порция 5.6.4, на 5a36302;
// три записи подряд совпали.
const EXPECTED = {
 "opened": {
  "status": {
   "text": "",
   "className": "clip__framing-status"
  },
  "badge": "auto",
  "mode": "auto",
  "button": false,
  "active": null,
  "versions": [],
  "player": "/files/fr-job/clip_1_0-01-00_%D0%9A%D0%BB%D0%B8%D0%BF%20c1.mp4",
  "links": {
   "url": "/files/fr-job/clip_1_0-01-00_%D0%9A%D0%BB%D0%B8%D0%BF%20c1.mp4",
   "vurl": null
  },
  "titleSize": "40.86px",
  "playerWidth": 638
 },
 "narrow": {
  "status": {
   "text": "",
   "className": "clip__framing-status"
  },
  "badge": "auto",
  "mode": "auto",
  "button": false,
  "active": null,
  "versions": [],
  "player": "/files/fr-job/clip_1_0-01-00_%D0%9A%D0%BB%D0%B8%D0%BF%20c1.mp4",
  "links": {
   "url": "/files/fr-job/clip_1_0-01-00_%D0%9A%D0%BB%D0%B8%D0%BF%20c1.mp4",
   "vurl": null
  },
  "titleSize": "27.01px",
  "playerWidth": 422
 },
 "wide again": {
  "status": {
   "text": "",
   "className": "clip__framing-status"
  },
  "badge": "auto",
  "mode": "auto",
  "button": false,
  "active": null,
  "versions": [],
  "player": "/files/fr-job/clip_1_0-01-00_%D0%9A%D0%BB%D0%B8%D0%BF%20c1.mp4",
  "links": {
   "url": "/files/fr-job/clip_1_0-01-00_%D0%9A%D0%BB%D0%B8%D0%BF%20c1.mp4",
   "vurl": null
  },
  "titleSize": "40.86px",
  "playerWidth": 638
 },
 "rendering": {
  "status": {
   "text": "Рендер кадрирования в ffmpeg…",
   "className": "clip__framing-status is-busy"
  },
  "badge": "blur",
  "mode": "blur",
  "button": true,
  "active": null,
  "versions": [],
  "player": "/files/fr-job/clip_1_0-01-00_%D0%9A%D0%BB%D0%B8%D0%BF%20c1.mp4",
  "links": {
   "url": "/files/fr-job/clip_1_0-01-00_%D0%9A%D0%BB%D0%B8%D0%BF%20c1.mp4",
   "vurl": null
  },
  "titleSize": "40.86px",
  "playerWidth": 638
 },
 "rendered": {
  "status": {
   "text": "✓ Готово: версия v2 (blur)",
   "className": "clip__framing-status is-success"
  },
  "badge": "v2 (blur)",
  "mode": "blur",
  "button": false,
  "active": "v2",
  "versions": [
   "v1",
   "v2"
  ],
  "player": "/files/fr-job/c1_vertical.v2.mp4",
  "links": {
   "url": "/files/fr-job/clip_1_0-01-00_%D0%9A%D0%BB%D0%B8%D0%BF%20c1.mp4",
   "vurl": "/files/fr-job/c1_vertical.v2.mp4"
  },
  "titleSize": "18.00px",
  "playerWidth": 281
 },
 "payload blur": {
  "clip_url": "/files/fr-job/clip_1_0-01-00_Клип c1.mp4",
  "vertical_url": null,
  "subtitle_url": "/files/fr-job/clip_1_0-01-00_Клип c1.ass",
  "mode": "blur",
  "manual_crop": null,
  "color_grade": {
   "brightness": 0,
   "contrast": 1,
   "saturation": 1,
   "gamma": 1
  }
 },
 "queue full": {
  "status": {
   "text": "Ошибка: Очередь обработки клипов заполнена. Повторите через несколько минут.",
   "className": "clip__framing-status is-error"
  },
  "badge": "v2 (blur)",
  "mode": "smart",
  "button": false,
  "active": "v2",
  "versions": [
   "v1",
   "v2"
  ],
  "player": "/files/fr-job/c1_vertical.v2.mp4",
  "links": {
   "url": "/files/fr-job/clip_1_0-01-00_%D0%9A%D0%BB%D0%B8%D0%BF%20c1.mp4",
   "vurl": "/files/fr-job/c1_vertical.v2.mp4"
  },
  "titleSize": "18.00px",
  "playerWidth": 281
 },
 "payload smart": {
  "clip_url": "/files/fr-job/clip_1_0-01-00_Клип c1.mp4",
  "vertical_url": "/files/fr-job/c1_vertical.v2.mp4",
  "subtitle_url": "/files/fr-job/clip_1_0-01-00_Клип c1.ass",
  "mode": "smart",
  "manual_crop": null,
  "color_grade": {
   "brightness": 0,
   "contrast": 1,
   "saturation": 1,
   "gamma": 1
  }
 }
};
