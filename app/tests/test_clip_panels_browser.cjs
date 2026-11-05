// Этап 5, порция 5.6.5а: панели заголовка, цвета и кадра в окне клипа.
// Сценарий записан на старом коде (legacy.js монтирует панели островами в
// карточку: renderTitlePanel, renderColorPanel, renderFramePanel) до того,
// как их стала рисовать сама карточка.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const LOOKS = [['resolution', '720p'], ['vertical', 'off']];
const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));

const STYLE_META = {
  profiles: { tiktok_classic: { colour: '#FFFFFF', size: 1, outline: 4, shadow: 2, plate: false,
    plate_colour: '#000000', plate_alpha: 0.55, plate_radius: 16, position: 'center', duration: 2.5, mode: 'intro' } },
  bounds: {}, base_size: { tiktok_classic: 108 },
  color_grade: { defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }, bounds: {} },
};

// Два топа: у момента c1 две карточки (чат и ML) — общие решения у пары.
function finishedRun() {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'pn-job')
    .replaceAll('<uuid:2>', 'pn-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  reply.ranking_groups = { mode: 'chat_ml_union' };
  const ranks = { c1: [1, 2], c2: [2, null], c3: [null, 1] };
  reply.clips.forEach(clip => Object.assign(clip, {
    ranking_mode: 'chat_ml_union', chat_rank: ranks[clip.candidate_id][0], ml_rank: ranks[clip.candidate_id][1],
  }));
  return reply;
}

// DUMP_PANELS=<файл> записывает факты вместо сверки — так сняты ожидания ниже.
const recorded = {};
const check = (name, actual) => {
  if (process.env.DUMP_PANELS) recorded[name] = actual;
  else assert.deepEqual(actual, EXPECTED[name], name);
};

// Панели заголовка, цвета и кадра у карточек момента c1 и у соседа c2.
const view = page => page.evaluate(() => {
  const panel = (card, id) => {
    const el = card.querySelector(`.clip__panel[data-tab="${id}"]`);
    if (!el) return null;
    return {
      hidden: el.hidden,
      text: el.textContent.replace(/\s+/g, ' ').trim(),
      controls: [...el.querySelectorAll('input, select, button')].map(c => [
        c.dataset.knob || c.dataset.grade || c.dataset.mode || c.dataset.pos || c.className,
        c.type === 'checkbox' ? c.checked : c.value,
        c.getAttribute('aria-pressed'), c.disabled,
      ]),
    };
  };
  const cards = [...document.querySelectorAll('#clipsList .clip')]
    .filter(card => ['uid-c1', 'uid-c2'].includes(card.dataset.serverKey));
  return Object.fromEntries(cards.map(card => [card.dataset.clipKey, {
    shown: !card.hidden,
    title: panel(card, 'title'),
    color: panel(card, 'color'),
    frame: panel(card, 'frame'),
    overlay: card.querySelector('.clip__title-overlay')?.className ?? null,
    filter: card.querySelector('.clip__player')?.style.filter || '',
  }]));
});

test('title, colour and frame panels: edits, the pair, clear and return, refusal and a rebuilt deck', { timeout: 150_000 }, async t => {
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
    const state = await mockHome(page, site.base, {
      'GET /api/title-style': { status: 200, body: STYLE_META },
      'POST /api/jobs': { status: 202, body: { job_id: 'pn-job' } },
      'GET /api/jobs/pn-job': { status: 200, body: finishedRun() },
      'POST /api/clips/rerender-framing': { status: 400, body: { detail: 'кадр не вышел' } },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 4
      && document.querySelector('#clipsList .clip .clip__title-panel, #clipsList .clip [data-knob="size"]'), null, { timeout: 15_000 });
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    check('opened', await view(page));

    // Заголовок: ручка правит пару и остальные карточки, крестик убирает, «Вернуть» — обратно.
    await card.locator('.clip__tab[data-tab="title"]').click();
    await card.locator('[data-knob="size"]').fill('1.4');
    await card.locator('.clip__seg.clip__pos button[data-pos="top"]').click();
    check('title edited', await view(page));
    await card.locator('.clip__tab-x[data-tab-clear="title"]').click();
    check('title cleared', await view(page));
    await card.locator('[data-title-return]').click();
    check('title returned', await view(page));
    await card.locator('.clip__title-reset').click();
    check('title reset', await view(page));

    // Цвет: правка — у пары, сброс — у обеих.
    await card.locator('.clip__tab[data-tab="color"]').click();
    await card.locator('[data-grade="brightness"]').fill('0.2');
    check('colour edited', await view(page));
    await card.locator('.clip__color-reset').click();
    check('colour reset', await view(page));

    // Кадр: режим и отказ сервера остаются на панели.
    await card.locator('.clip__tab[data-tab="frame"]').click();
    await card.locator('.clip__framing-mode-btn[data-mode="smart"]').click();
    await card.locator('.btn--rerender-framing').click();
    await card.locator('.clip__framing-status.is-refusal').waitFor();
    check('frame refused', await view(page));

    // Колода пересобрана (удаление соседа и отмена) — панели те же.
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    const neighbor = page.locator('#clipDeck .cliptile[data-server-key="uid-c2"]');
    await neighbor.hover();
    await neighbor.locator('.cliptile__act--delete').click();
    await page.locator('#clipToasts .cliptoast__undo').click();
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 4);
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    check('deck rebuilt', await view(page));

    // Запись — в файл: длинную строку вывод node --test режет посреди буквы.
    if (process.env.DUMP_PANELS) fs.writeFileSync(process.env.DUMP_PANELS, JSON.stringify(recorded, null, 1));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await closeBrowserSite(browser, site);
  }
});

// Записано на старом коде (legacy.js монтирует панели островами), этап 5,
// порция 5.6.5а, на a1d9def; три записи подряд совпали.
const EXPECTED = {
 "opened": {
  "chat-k3ho3d": {
   "shown": true,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "chat-k3ho3e": {
   "shown": false,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "ml-k3ho3d": {
   "shown": false,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  }
 },
 "title edited": {
  "chat-k3ho3d": {
   "shown": true,
   "title": {
    "hidden": false,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.40Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1.4",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "true",
      false
     ],
     [
      "center",
      "",
      "false",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "chat-k3ho3e": {
   "shown": false,
   "title": {
    "hidden": false,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.40Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1.4",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "true",
      false
     ],
     [
      "center",
      "",
      "false",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "ml-k3ho3d": {
   "shown": false,
   "title": {
    "hidden": false,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.40Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1.4",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "true",
      false
     ],
     [
      "center",
      "",
      "false",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  }
 },
 "title cleared": {
  "chat-k3ho3d": {
   "shown": true,
   "title": {
    "hidden": false,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.40Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1.4",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "true",
      false
     ],
     [
      "center",
      "",
      "false",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay is-off",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "chat-k3ho3e": {
   "shown": false,
   "title": {
    "hidden": false,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.40Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1.4",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "true",
      false
     ],
     [
      "center",
      "",
      "false",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "ml-k3ho3d": {
   "shown": false,
   "title": {
    "hidden": false,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.40Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1.4",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "true",
      false
     ],
     [
      "center",
      "",
      "false",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay is-off",
   "filter": "brightness(1) contrast(1) saturate(1)"
  }
 },
 "title returned": {
  "chat-k3ho3d": {
   "shown": true,
   "title": {
    "hidden": false,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.40Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1.4",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "true",
      false
     ],
     [
      "center",
      "",
      "false",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "chat-k3ho3e": {
   "shown": false,
   "title": {
    "hidden": false,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.40Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1.4",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "true",
      false
     ],
     [
      "center",
      "",
      "false",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "ml-k3ho3d": {
   "shown": false,
   "title": {
    "hidden": false,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.40Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1.4",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "true",
      false
     ],
     [
      "center",
      "",
      "false",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  }
 },
 "title reset": {
  "chat-k3ho3d": {
   "shown": true,
   "title": {
    "hidden": false,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "chat-k3ho3e": {
   "shown": false,
   "title": {
    "hidden": false,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "ml-k3ho3d": {
   "shown": false,
   "title": {
    "hidden": false,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  }
 },
 "colour edited": {
  "chat-k3ho3d": {
   "shown": true,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": false,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость +0.20Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0.2",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1.2) contrast(1) saturate(1)"
  },
  "chat-k3ho3e": {
   "shown": false,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": false,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "ml-k3ho3d": {
   "shown": false,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": false,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость +0.20Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0.2",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1.2) contrast(1) saturate(1)"
  }
 },
 "colour reset": {
  "chat-k3ho3d": {
   "shown": true,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": false,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "chat-k3ho3e": {
   "shown": false,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": false,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "ml-k3ho3d": {
   "shown": false,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": false,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": true,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  }
 },
 "frame refused": {
  "chat-k3ho3d": {
   "shown": true,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": false,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.smartАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клипкадр не вышел",
    "controls": [
     [
      "auto",
      "",
      "false",
      false
     ],
     [
      "smart",
      "",
      "true",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "chat-k3ho3e": {
   "shown": false,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": false,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "ml-k3ho3d": {
   "shown": false,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": false,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  }
 },
 "deck rebuilt": {
  "chat-k3ho3d": {
   "shown": true,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": false,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.smartАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клипкадр не вышел",
    "controls": [
     [
      "auto",
      "",
      "false",
      false
     ],
     [
      "smart",
      "",
      "true",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "chat-k3ho3e": {
   "shown": false,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": false,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  },
  "ml-k3ho3d": {
   "shown": false,
   "title": {
    "hidden": true,
    "text": "Заголовок убран: в видео его не будет. Название клипа останется.ВернутьОдно оформление на все клипы прогона.Вернуть как в профилеТекстЦвет текстаКегль ×1.00Обводка 4Тень 2ПодложкаПодложка под текстомЦвет подложкиПлотность подложки 55%Скругление углов 16ПоказРежим заголовкаВ началеПостоянныйПоложение в кадреСверхуЦентрСнизуДержится в кадре 2.5 сПресеты оформленияПока пусто: настройте заголовок и сохраните его под именем.Сохранить как пресет",
    "controls": [
     [
      "clip__ghost",
      "",
      null,
      false
     ],
     [
      "clip__panel-reset clip__title-reset",
      "",
      null,
      false
     ],
     [
      "colour",
      "#ffffff",
      null,
      false
     ],
     [
      "size",
      "1",
      null,
      false
     ],
     [
      "outline",
      "4",
      null,
      false
     ],
     [
      "shadow",
      "2",
      null,
      false
     ],
     [
      "plate",
      false,
      null,
      false
     ],
     [
      "plate_colour",
      "#000000",
      null,
      false
     ],
     [
      "plate_alpha",
      "0.55",
      null,
      false
     ],
     [
      "plate_radius",
      "16",
      null,
      false
     ],
     [
      "intro",
      "",
      "true",
      false
     ],
     [
      "static",
      "",
      "false",
      false
     ],
     [
      "top",
      "",
      "false",
      false
     ],
     [
      "center",
      "",
      "true",
      false
     ],
     [
      "bottom",
      "",
      "false",
      false
     ],
     [
      "duration",
      "2.5",
      null,
      false
     ],
     [
      "clip__preset-name",
      "",
      null,
      false
     ],
     [
      "clip__ghost clip__preset-save-btn",
      "",
      null,
      false
     ]
    ]
   },
   "color": {
    "hidden": true,
    "text": "Своя настройка у каждого клипа. В файл попадает вместе с заголовком.Сбросить цветокорЯркость 0.00Контраст ×1.00Насыщенность ×1.00Гамма / средние тона ×1.00",
    "controls": [
     [
      "clip__panel-reset clip__color-reset",
      "",
      null,
      false
     ],
     [
      "brightness",
      "0",
      null,
      false
     ],
     [
      "contrast",
      "1",
      null,
      false
     ],
     [
      "saturation",
      "1",
      null,
      false
     ],
     [
      "gamma",
      "1",
      null,
      false
     ]
    ]
   },
   "frame": {
    "hidden": false,
    "text": "Как вертикальная версия кадрирует исходник. Меняется после перерендера.autoАвтоматическиautoСледить за действиемsmartПо говорящемуasdПолный кадр с размытиемblurВебка + экранlayoutРучная рамкаmanualПеретащите рамку и потяните за углы, чтобы выбрать область.Пропорция 9:16По центру 9:169:16Кадр00:00X: 34% Y: 0% W: 32% H: 100%Перерендерить клип",
    "controls": [
     [
      "auto",
      "",
      "true",
      false
     ],
     [
      "smart",
      "",
      "false",
      false
     ],
     [
      "asd",
      "",
      "false",
      false
     ],
     [
      "blur",
      "",
      "false",
      false
     ],
     [
      "layout",
      "",
      "false",
      false
     ],
     [
      "manual",
      "",
      "false",
      false
     ],
     [
      "clip__ghost clip__crop-lock is-active",
      "",
      "true",
      false
     ],
     [
      "clip__ghost clip__crop-center",
      "",
      null,
      false
     ],
     [
      "clip__crop-scrub",
      "0",
      null,
      false
     ],
     [
      "clip__ghost btn--rerender-framing",
      "",
      null,
      false
     ]
    ]
   },
   "overlay": "clip__title-overlay",
   "filter": "brightness(1) contrast(1) saturate(1)"
  }
 }
};
