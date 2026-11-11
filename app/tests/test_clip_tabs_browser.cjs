// Этап 5, порция 5.6.1: вкладки окна клипа. Сценарий записан на старом коде
// (legacy.js держит выбранную вкладку в STAGE_TAB, прячет панели руками и
// перерисовывает сводки на кнопках по каждому поводу) до переноса в React.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const LOOKS = [['resolution', '720p'], ['vertical', 'off']];
const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));
const TITLE_PROFILE = { colour: '#ffffff', size: 1, outline: 4, shadow: 2, plate: false,
  plate_colour: '#000000', plate_alpha: 0.55, plate_radius: 16, position: 'center',
  duration: 2.5, mode: 'intro' };

/** Готовый прогон: у двух первых клипов есть слова (вкладка «Субтитры»), у третьего нет. */
function finishedRun() {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'tabs-job')
    .replaceAll('<uuid:2>', 'tabs-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  for (const clip of reply.clips.slice(0, 2)) Object.assign(clip, { words: true, subtitle_lines: 4 });
  return reply;
}

// DUMP_TABS=1 записывает факты вместо сверки — так сняты ожидания ниже.
const recorded = {};
const check = (name, actual) => {
  if (process.env.DUMP_TABS) recorded[name] = actual;
  else assert.deepEqual(actual, EXPECTED[name], name);
};

// Вкладки открытого клипа: кнопки со сводками и крестиками, открытая панель, фокус.
const tabs = page => page.evaluate(() => {
  const card = document.querySelector('#clipStage .clip:not([hidden])');
  if (!card) return null;
  const focused = document.activeElement;
  return {
    clip: card.dataset.serverKey,
    buttons: [...card.querySelectorAll('.clip__tab')].map(tab => {
      const x = card.querySelector(`.clip__tab-x[data-tab-clear="${tab.dataset.tab}"]`);
      return [
        tab.dataset.tab,
        [...tab.classList].filter(c => c !== 'clip__tab').sort().join(' '),
        tab.getAttribute('aria-expanded'),
        tab.querySelector('.clip__tab-name')?.textContent ?? null,
        tab.querySelector('.clip__tab-val')?.textContent ?? null,
        tab.querySelector('.clip__tab-pv')?.getAttribute('style') ?? '',
        x ? (x.hidden ? 'x hidden' : 'x ' + x.getAttribute('aria-label')) : '',
      ];
    }),
    panels: [...card.querySelectorAll('.clip__panel')].filter(panel => !panel.hidden).map(panel => panel.dataset.tab),
    focus: focused?.classList.contains('clip__tab') ? 'tab ' + focused.dataset.tab
      : focused?.classList.contains('clip__tab-x') ? 'x ' + focused.dataset.tabClear : focused?.tagName ?? null,
  };
});

const tab = (page, id) => page.locator(`#clipStage .clip:not([hidden]) .clip__tab[data-tab="${id}"]`);
const settle = page => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => setTimeout(resolve, 0))));

test('clip tabs: summaries, open and collapse, clear, and the open tab follows the window', { timeout: 120_000 }, async t => {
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
    const reply = finishedRun();
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 200, body: { profiles: { tiktok_classic: TITLE_PROFILE },
        bounds: {}, base_size: { tiktok_classic: 108 },
        color_grade: { defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }, bounds: {} } } },
      'POST /api/jobs': { status: 202, body: { job_id: 'tabs-job' } },
      'GET /api/jobs/tabs-job': { status: 200, body: reply },
      'GET /api/clips/subtitles': { status: 200, body: { subtitles: [] } },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '100%'
      && document.querySelectorAll('#clipDeck .cliptile').length === 3, null, { timeout: 15_000 });

    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open
      && document.querySelector('#clipStage .clip:not([hidden]) .clip__tab'));
    await settle(page);
    check('fresh', await tabs(page));

    // Вкладка открывается щелчком и сворачивается повторным.
    await tab(page, 'title').click();
    await settle(page);
    check('title open', await tabs(page));
    await tab(page, 'title').click();
    await settle(page);
    check('collapsed', await tabs(page));

    // Правка цвета видна на кнопке; крестик сбрасывает её, фокус — на вкладку.
    await tab(page, 'color').click();
    await page.locator('#clipStage .clip:not([hidden]) [data-grade="brightness"]').fill('0.2');
    await settle(page);
    check('color edited', await tabs(page));
    await page.locator('#clipStage .clip:not([hidden]) .clip__tab-x[data-tab-clear="color"]').click();
    await settle(page);
    check('color cleared', await tabs(page));

    // Субтитры: стиль и положение — на кнопке; крестик выключает их.
    await tab(page, 'subs').click();
    await page.locator('#clipStage .clip:not([hidden]) .clip__subs-style[data-sub-style="marker_box"]').click();
    await page.locator('#clipStage .clip:not([hidden]) .clip__subs-pos[data-sub-pos="middle"]').click();
    await settle(page);
    check('subs styled', await tabs(page));
    await page.locator('#clipStage .clip:not([hidden]) .clip__tab-x[data-tab-clear="subs"]').click();
    await settle(page);
    check('subs off', await tabs(page));

    // Заголовок убран крестиком: на кнопке пусто, крестик спрятан.
    await page.locator('#clipStage .clip:not([hidden]) .clip__tab-x[data-tab-clear="title"]').click();
    await settle(page);
    check('title off', await tabs(page));

    // Открытая вкладка идёт за окном: следующий клип, клип без слов, повторное открытие.
    await tab(page, 'frame').click();
    await page.locator('#clipStageNext').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden])')?.dataset.serverKey === 'uid-c2');
    await settle(page);
    check('next clip', await tabs(page));
    await tab(page, 'subs').click();
    await page.locator('#clipStageNext').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden])')?.dataset.serverKey === 'uid-c3');
    await settle(page);
    check('no words', await tabs(page));
    await tab(page, 'color').click();
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    await settle(page);
    check('reopened', await tabs(page));

    if (process.env.DUMP_TABS) {
      const snapshot = JSON.stringify({ recorded, errors: state.errors, unexpected: state.unexpected }, null, 2) + '\n';
      if (process.env.DUMP_TABS === '1') console.log('RECORDED ' + snapshot);
      else fs.writeFileSync(process.env.DUMP_TABS, snapshot);
    }
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await closeBrowserSite(browser, site);
  }
});

// Записано на старом коде (legacy.js держит вкладку в STAGE_TAB и перерисовывает
// кнопки руками), этап 5, порция 5.6.1, на 1c034f3; три записи подряд совпали.
// Намеренное отличие (перенос в React), в старой записи было иначе:
// - color cleared, subs off, title off: после крестика фокус на кнопке вкладки,
//   как и обещал clearClipTab. Старый код прятал крестик раньше, чем проверял,
//   где фокус, и фокус падал на body.
const EXPECTED = {
 "fresh": {
  "clip": "uid-c1",
  "buttons": [
   [
    "title",
    "clip__tab--title has-x is-on",
    "false",
    "Заголовок",
    "Центр · ×1.00",
    "color: rgb(255, 255, 255); -webkit-text-stroke: 1px rgb(0, 0, 0);",
    "x Убрать заголовок из видео"
   ],
   [
    "subs",
    "clip__tab--subs has-x is-on",
    "false",
    "Субтитры",
    "Классический · Авто",
    "font-family: \"Peakclip Title\";",
    "x Убрать субтитры из видео"
   ],
   [
    "color",
    "clip__tab--color",
    "false",
    "Цвет",
    "",
    "filter: brightness(1) contrast(1) saturate(1);",
    "x hidden"
   ],
   [
    "frame",
    "clip__tab--frame",
    "false",
    "Кадр 9:16",
    "Автоматически",
    "",
    ""
   ],
   [
    "music",
    "clip__tab--music",
    "false",
    "Музыка",
    "",
    "",
    "x hidden"
   ],
   [
    "footage",
    "clip__tab--footage",
    "false",
    "Вставка",
    "",
    "",
    "x hidden"
   ]
  ],
  "panels": [],
  "focus": "BUTTON"
 },
 "title open": {
  "clip": "uid-c1",
  "buttons": [
   [
    "title",
    "clip__tab--title has-x is-on",
    "true",
    "Заголовок",
    "Центр · ×1.00",
    "color: rgb(255, 255, 255); -webkit-text-stroke: 1px rgb(0, 0, 0);",
    "x Убрать заголовок из видео"
   ],
   [
    "subs",
    "clip__tab--subs has-x is-on",
    "false",
    "Субтитры",
    "Классический · Авто",
    "font-family: \"Peakclip Title\";",
    "x Убрать субтитры из видео"
   ],
   [
    "color",
    "clip__tab--color",
    "false",
    "Цвет",
    "",
    "filter: brightness(1) contrast(1) saturate(1);",
    "x hidden"
   ],
   [
    "frame",
    "clip__tab--frame",
    "false",
    "Кадр 9:16",
    "Автоматически",
    "",
    ""
   ],
   [
    "music",
    "clip__tab--music",
    "false",
    "Музыка",
    "",
    "",
    "x hidden"
   ],
   [
    "footage",
    "clip__tab--footage",
    "false",
    "Вставка",
    "",
    "",
    "x hidden"
   ]
  ],
  "panels": [
   "title"
  ],
  "focus": "tab title"
 },
 "collapsed": {
  "clip": "uid-c1",
  "buttons": [
   [
    "title",
    "clip__tab--title has-x is-on",
    "false",
    "Заголовок",
    "Центр · ×1.00",
    "color: rgb(255, 255, 255); -webkit-text-stroke: 1px rgb(0, 0, 0);",
    "x Убрать заголовок из видео"
   ],
   [
    "subs",
    "clip__tab--subs has-x is-on",
    "false",
    "Субтитры",
    "Классический · Авто",
    "font-family: \"Peakclip Title\";",
    "x Убрать субтитры из видео"
   ],
   [
    "color",
    "clip__tab--color",
    "false",
    "Цвет",
    "",
    "filter: brightness(1) contrast(1) saturate(1);",
    "x hidden"
   ],
   [
    "frame",
    "clip__tab--frame",
    "false",
    "Кадр 9:16",
    "Автоматически",
    "",
    ""
   ],
   [
    "music",
    "clip__tab--music",
    "false",
    "Музыка",
    "",
    "",
    "x hidden"
   ],
   [
    "footage",
    "clip__tab--footage",
    "false",
    "Вставка",
    "",
    "",
    "x hidden"
   ]
  ],
  "panels": [],
  "focus": "tab title"
 },
 "color edited": {
  "clip": "uid-c1",
  "buttons": [
   [
    "title",
    "clip__tab--title has-x is-on",
    "false",
    "Заголовок",
    "Центр · ×1.00",
    "color: rgb(255, 255, 255); -webkit-text-stroke: 1px rgb(0, 0, 0);",
    "x Убрать заголовок из видео"
   ],
   [
    "subs",
    "clip__tab--subs has-x is-on",
    "false",
    "Субтитры",
    "Классический · Авто",
    "font-family: \"Peakclip Title\";",
    "x Убрать субтитры из видео"
   ],
   [
    "color",
    "clip__tab--color has-x is-on",
    "true",
    "Цвет",
    "Яркость",
    "filter: brightness(1.2) contrast(1) saturate(1);",
    "x Сбросить цветокор"
   ],
   [
    "frame",
    "clip__tab--frame",
    "false",
    "Кадр 9:16",
    "Автоматически",
    "",
    ""
   ],
   [
    "music",
    "clip__tab--music",
    "false",
    "Музыка",
    "",
    "",
    "x hidden"
   ],
   [
    "footage",
    "clip__tab--footage",
    "false",
    "Вставка",
    "",
    "",
    "x hidden"
   ]
  ],
  "panels": [
   "color"
  ],
  "focus": "INPUT"
 },
 "color cleared": {
  "clip": "uid-c1",
  "buttons": [
   [
    "title",
    "clip__tab--title has-x is-on",
    "false",
    "Заголовок",
    "Центр · ×1.00",
    "color: rgb(255, 255, 255); -webkit-text-stroke: 1px rgb(0, 0, 0);",
    "x Убрать заголовок из видео"
   ],
   [
    "subs",
    "clip__tab--subs has-x is-on",
    "false",
    "Субтитры",
    "Классический · Авто",
    "font-family: \"Peakclip Title\";",
    "x Убрать субтитры из видео"
   ],
   [
    "color",
    "clip__tab--color",
    "true",
    "Цвет",
    "",
    "filter: brightness(1) contrast(1) saturate(1);",
    "x hidden"
   ],
   [
    "frame",
    "clip__tab--frame",
    "false",
    "Кадр 9:16",
    "Автоматически",
    "",
    ""
   ],
   [
    "music",
    "clip__tab--music",
    "false",
    "Музыка",
    "",
    "",
    "x hidden"
   ],
   [
    "footage",
    "clip__tab--footage",
    "false",
    "Вставка",
    "",
    "",
    "x hidden"
   ]
  ],
  "panels": [
   "color"
  ],
  "focus": "tab color"
 },
 "subs styled": {
  "clip": "uid-c1",
  "buttons": [
   [
    "title",
    "clip__tab--title has-x is-on",
    "false",
    "Заголовок",
    "Центр · ×1.00",
    "color: rgb(255, 255, 255); -webkit-text-stroke: 1px rgb(0, 0, 0);",
    "x Убрать заголовок из видео"
   ],
   [
    "subs",
    "clip__tab--subs has-x is-on",
    "true",
    "Субтитры",
    "Плашка · По центру",
    "font-family: \"Peakclip Sub Marker\";",
    "x Убрать субтитры из видео"
   ],
   [
    "color",
    "clip__tab--color",
    "false",
    "Цвет",
    "",
    "filter: brightness(1) contrast(1) saturate(1);",
    "x hidden"
   ],
   [
    "frame",
    "clip__tab--frame",
    "false",
    "Кадр 9:16",
    "Автоматически",
    "",
    ""
   ],
   [
    "music",
    "clip__tab--music",
    "false",
    "Музыка",
    "",
    "",
    "x hidden"
   ],
   [
    "footage",
    "clip__tab--footage",
    "false",
    "Вставка",
    "",
    "",
    "x hidden"
   ]
  ],
  "panels": [
   "subs"
  ],
  "focus": "BUTTON"
 },
 "subs off": {
  "clip": "uid-c1",
  "buttons": [
   [
    "title",
    "clip__tab--title has-x is-on",
    "false",
    "Заголовок",
    "Центр · ×1.00",
    "color: rgb(255, 255, 255); -webkit-text-stroke: 1px rgb(0, 0, 0);",
    "x Убрать заголовок из видео"
   ],
   [
    "subs",
    "clip__tab--subs",
    "true",
    "Субтитры",
    "",
    "",
    "x hidden"
   ],
   [
    "color",
    "clip__tab--color",
    "false",
    "Цвет",
    "",
    "filter: brightness(1) contrast(1) saturate(1);",
    "x hidden"
   ],
   [
    "frame",
    "clip__tab--frame",
    "false",
    "Кадр 9:16",
    "Автоматически",
    "",
    ""
   ],
   [
    "music",
    "clip__tab--music",
    "false",
    "Музыка",
    "",
    "",
    "x hidden"
   ],
   [
    "footage",
    "clip__tab--footage",
    "false",
    "Вставка",
    "",
    "",
    "x hidden"
   ]
  ],
  "panels": [
   "subs"
  ],
  "focus": "tab subs"
 },
 "title off": {
  "clip": "uid-c1",
  "buttons": [
   [
    "title",
    "clip__tab--title",
    "false",
    "Заголовок",
    "",
    "",
    "x hidden"
   ],
   [
    "subs",
    "clip__tab--subs",
    "true",
    "Субтитры",
    "",
    "",
    "x hidden"
   ],
   [
    "color",
    "clip__tab--color",
    "false",
    "Цвет",
    "",
    "filter: brightness(1) contrast(1) saturate(1);",
    "x hidden"
   ],
   [
    "frame",
    "clip__tab--frame",
    "false",
    "Кадр 9:16",
    "Автоматически",
    "",
    ""
   ],
   [
    "music",
    "clip__tab--music",
    "false",
    "Музыка",
    "",
    "",
    "x hidden"
   ],
   [
    "footage",
    "clip__tab--footage",
    "false",
    "Вставка",
    "",
    "",
    "x hidden"
   ]
  ],
  "panels": [
   "subs"
  ],
  "focus": "tab title"
 },
 "next clip": {
  "clip": "uid-c2",
  "buttons": [
   [
    "title",
    "clip__tab--title has-x is-on",
    "false",
    "Заголовок",
    "Центр · ×1.00",
    "color: rgb(255, 255, 255); -webkit-text-stroke: 1px rgb(0, 0, 0);",
    "x Убрать заголовок из видео"
   ],
   [
    "subs",
    "clip__tab--subs has-x is-on",
    "false",
    "Субтитры",
    "Классический · Авто",
    "font-family: \"Peakclip Title\";",
    "x Убрать субтитры из видео"
   ],
   [
    "color",
    "clip__tab--color",
    "false",
    "Цвет",
    "",
    "filter: brightness(1) contrast(1) saturate(1);",
    "x hidden"
   ],
   [
    "frame",
    "clip__tab--frame",
    "true",
    "Кадр 9:16",
    "Автоматически",
    "",
    ""
   ],
   [
    "music",
    "clip__tab--music",
    "false",
    "Музыка",
    "",
    "",
    "x hidden"
   ],
   [
    "footage",
    "clip__tab--footage",
    "false",
    "Вставка",
    "",
    "",
    "x hidden"
   ]
  ],
  "panels": [
   "frame"
  ],
  "focus": "BUTTON"
 },
 "no words": {
  "clip": "uid-c3",
  "buttons": [
   [
    "title",
    "clip__tab--title has-x is-on",
    "false",
    "Заголовок",
    "Центр · ×1.00",
    "color: rgb(255, 255, 255); -webkit-text-stroke: 1px rgb(0, 0, 0);",
    "x Убрать заголовок из видео"
   ],
   [
    "color",
    "clip__tab--color",
    "false",
    "Цвет",
    "",
    "filter: brightness(1) contrast(1) saturate(1);",
    "x hidden"
   ],
   [
    "frame",
    "clip__tab--frame",
    "false",
    "Кадр 9:16",
    "Автоматически",
    "",
    ""
   ],
   [
    "music",
    "clip__tab--music",
    "false",
    "Музыка",
    "",
    "",
    "x hidden"
   ],
   [
    "footage",
    "clip__tab--footage",
    "false",
    "Вставка",
    "",
    "",
    "x hidden"
   ]
  ],
  "panels": [],
  "focus": "BUTTON"
 },
 "reopened": {
  "clip": "uid-c1",
  "buttons": [
   [
    "title",
    "clip__tab--title",
    "false",
    "Заголовок",
    "",
    "",
    "x hidden"
   ],
   [
    "subs",
    "clip__tab--subs",
    "false",
    "Субтитры",
    "",
    "",
    "x hidden"
   ],
   [
    "color",
    "clip__tab--color",
    "true",
    "Цвет",
    "",
    "filter: brightness(1) contrast(1) saturate(1);",
    "x hidden"
   ],
   [
    "frame",
    "clip__tab--frame",
    "false",
    "Кадр 9:16",
    "Автоматически",
    "",
    ""
   ],
   [
    "music",
    "clip__tab--music",
    "false",
    "Музыка",
    "",
    "",
    "x hidden"
   ],
   [
    "footage",
    "clip__tab--footage",
    "false",
    "Вставка",
    "",
    "",
    "x hidden"
   ]
  ],
  "panels": [
   "color"
  ],
  "focus": "BUTTON"
 }
};
