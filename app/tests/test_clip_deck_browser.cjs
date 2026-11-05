// Этап 5, порция 5.5: колода клипов. Сценарий записан на старом коде
// (legacy.js рисует и правит плитки) до переноса колоды на React.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const LOOKS = [['resolution', '720p'], ['vertical', 'off']];
const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));

function finishedRun() {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  return JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'deck-job')
    .replaceAll('<uuid:2>', 'deck-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
}

// DUMP_DECK=1 записывает факты вместо сверки — так сняты ожидания ниже.
const recorded = {};
const check = (name, actual) => {
  if (process.env.DUMP_DECK) recorded[name] = actual;
  else assert.deepEqual(actual, EXPECTED[name], name);
};

// Колода одним снимком, в одном такте страницы: то, что видит и чем пользуется человек.
const deck = page => page.evaluate(() => {
  const root = document.querySelector('#clipDeck');
  const label = el => el ? el.getAttribute('aria-label') : null;
  return {
    classes: [...root.classList].filter(c => c !== 'clipdeck').sort(),
    items: [...root.children].map(node => node.classList.contains('cliptile') ? {
      key: node.dataset.clipKey, server: node.dataset.serverKey ?? null, rank: node.dataset.rank ?? null,
      // Подсветку после закрытия окна (is-flashed) снимает таймер на 1,2 с — она проверяется отдельно.
      classes: [...node.classList].filter(c => c !== 'cliptile' && c !== 'is-flashed').sort(),
      medal: node.querySelector('.cliptile__rank')?.textContent ?? null,
      medalTop: node.querySelector('.cliptile__rank')?.classList.contains('cliptile__rank--top') ?? null,
      name: node.querySelector('.cliptile__name')?.textContent ?? null,
      marks: [...node.querySelectorAll('.cliptile__mark')].map(m => [...m.classList].sort().join(' ') + ':' + m.textContent),
      open: label(node.querySelector('.cliptile__open')),
      del: label(node.querySelector('.cliptile__act--delete')),
      replace: label(node.querySelector('.cliptile__act--replace')),
      disabled: [...node.querySelectorAll('.cliptile__act')].map(b => b.disabled),
    } : { other: [...node.classList].sort().join(' '), text: node.textContent }),
    focus: document.activeElement?.closest?.('.cliptile')?.dataset.serverKey
      ? `${document.activeElement.closest('.cliptile').dataset.serverKey}:${[...document.activeElement.classList].join(' ')}` : null,
  };
});

test('clip deck: tiles, open, rename, burn mark, delete shifts ranks and focus', { timeout: 120_000 }, async t => {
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
    const deleted = fixture('DELETE /api/jobs/{job_id}/clips/{key}', 'ok').response;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'deck-job' } },
      'GET /api/jobs/deck-job': { status: 200, body: reply },
      'POST /api/clips/rerender-title': { status: 200, body: { version_id: 'v2', active_version: 'v2',
        versions: [{ id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: false },
          { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: true }],
        url: '/files/deck-job/rendered.mp4', title: 'Новое имя плитки' } },
      ...Object.fromEntries(['uid-c1', 'uid-c2', 'uid-c3'].map(key => [`DELETE /api/jobs/deck-job/clips/${key}`, deleted])),
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '100%'
      && document.querySelectorAll('#clipDeck .cliptile').length === 3, null, { timeout: 15_000 });
    check('initial', await deck(page));

    await page.locator('#clipDeck .cliptile[data-server-key="uid-c2"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    check('opened', await deck(page));

    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__title-input').fill('Новое имя плитки');
    check('renamed', await deck(page));

    await card.locator('.clip__dl-more').click();
    await card.locator('[data-dl-act="burn"]').click();
    await page.waitForFunction(() => document.querySelector('#clipDeck .cliptile[data-server-key="uid-c2"] .cliptile__mark--burned'),
      null, { timeout: 15_000 });
    check('burned', await deck(page));

    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    // Вернувшийся к колоде взгляд находит плитку закрытого клипа по подсветке.
    await page.waitForFunction(() => document.querySelector('#clipDeck .cliptile[data-server-key="uid-c2"]')
      ?.classList.contains('is-flashed'), null, { timeout: 2_000 });

    // Удаление первой плитки: место и корона переходят к следующей, фокус — к соседу.
    await page.clock.install();
    const first = page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]');
    await first.hover();
    await first.locator('.cliptile__act--delete').click();
    await page.waitForFunction(() => !document.querySelector('#clipDeck .cliptile[data-server-key="uid-c1"]'));
    check('pending', await deck(page));
    await page.clock.fastForward(5_001);
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 2);
    await page.waitForTimeout(100);
    check('deleted', await deck(page));
    if (process.env.DUMP_DECK) console.log('RECORDED ' + JSON.stringify(recorded) + ' ERRORS ' + JSON.stringify(state.errors));
    assert.equal(state.seen.filter(r => r.method === 'DELETE').length, 1);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await closeBrowserSite(browser, site);
  }
});

// Записано на старом коде (legacy.js рисует колоду), этап 5, порция 5.5.
// renamed и burned: подписи кнопок второй плитки — с новым именем. Старый код
// держал прежнее до сдвига мест (syncRanks); колода на React (5.5б) — нет.
const EXPECTED = {
 initial: {
  classes: [
   "clipdeck--h",
   "clipdeck--manage",
   "clipdeck--replace"
  ],
  items: [
   {
    key: "k3ho3d",
    server: "uid-c1",
    rank: "1",
    classes: [
     "cliptile--top"
    ],
    medal: "1",
    medalTop: true,
    name: "Клип c1",
    marks: [],
    open: "Открыть: Место 1. Клип c1",
    del: "Удалить: Место 1. Клип c1",
    replace: "Заменить: Место 1. Клип c1",
    disabled: [
     false,
     false
    ]
   },
   {
    key: "k3ho3e",
    server: "uid-c2",
    rank: "2",
    classes: [],
    medal: "2",
    medalTop: false,
    name: "Клип c2",
    marks: [],
    open: "Открыть: Место 2. Клип c2",
    del: "Удалить: Место 2. Клип c2",
    replace: "Заменить: Место 2. Клип c2",
    disabled: [
     false,
     false
    ]
   },
   {
    key: "k3ho3f",
    server: "uid-c3",
    rank: "3",
    classes: [],
    medal: "3",
    medalTop: false,
    name: "Клип c3",
    marks: [],
    open: "Открыть: Место 3. Клип c3",
    del: "Удалить: Место 3. Клип c3",
    replace: "Заменить: Место 3. Клип c3",
    disabled: [
     false,
     false
    ]
   }
  ],
  focus: null
 },
 opened: {
  classes: [
   "clipdeck--h",
   "clipdeck--manage",
   "clipdeck--replace"
  ],
  items: [
   {
    key: "k3ho3d",
    server: "uid-c1",
    rank: "1",
    classes: [
     "cliptile--top"
    ],
    medal: "1",
    medalTop: true,
    name: "Клип c1",
    marks: [],
    open: "Открыть: Место 1. Клип c1",
    del: "Удалить: Место 1. Клип c1",
    replace: "Заменить: Место 1. Клип c1",
    disabled: [
     false,
     false
    ]
   },
   {
    key: "k3ho3e",
    server: "uid-c2",
    rank: "2",
    classes: [
     "is-open"
    ],
    medal: "2",
    medalTop: false,
    name: "Клип c2",
    marks: [],
    open: "Открыть: Место 2. Клип c2",
    del: "Удалить: Место 2. Клип c2",
    replace: "Заменить: Место 2. Клип c2",
    disabled: [
     false,
     false
    ]
   },
   {
    key: "k3ho3f",
    server: "uid-c3",
    rank: "3",
    classes: [],
    medal: "3",
    medalTop: false,
    name: "Клип c3",
    marks: [],
    open: "Открыть: Место 3. Клип c3",
    del: "Удалить: Место 3. Клип c3",
    replace: "Заменить: Место 3. Клип c3",
    disabled: [
     false,
     false
    ]
   }
  ],
  focus: null
 },
 renamed: {
  classes: [
   "clipdeck--h",
   "clipdeck--manage",
   "clipdeck--replace"
  ],
  items: [
   {
    key: "k3ho3d",
    server: "uid-c1",
    rank: "1",
    classes: [
     "cliptile--top"
    ],
    medal: "1",
    medalTop: true,
    name: "Клип c1",
    marks: [],
    open: "Открыть: Место 1. Клип c1",
    del: "Удалить: Место 1. Клип c1",
    replace: "Заменить: Место 1. Клип c1",
    disabled: [
     false,
     false
    ]
   },
   {
    key: "k3ho3e",
    server: "uid-c2",
    rank: "2",
    classes: [
     "is-open"
    ],
    medal: "2",
    medalTop: false,
    name: "Новое имя плитки",
    marks: [],
    open: "Открыть: Место 2. Новое имя плитки",
    del: "Удалить: Место 2. Новое имя плитки",
    replace: "Заменить: Место 2. Новое имя плитки",
    disabled: [
     false,
     false
    ]
   },
   {
    key: "k3ho3f",
    server: "uid-c3",
    rank: "3",
    classes: [],
    medal: "3",
    medalTop: false,
    name: "Клип c3",
    marks: [],
    open: "Открыть: Место 3. Клип c3",
    del: "Удалить: Место 3. Клип c3",
    replace: "Заменить: Место 3. Клип c3",
    disabled: [
     false,
     false
    ]
   }
  ],
  focus: null
 },
 burned: {
  classes: [
   "clipdeck--h",
   "clipdeck--manage",
   "clipdeck--replace"
  ],
  items: [
   {
    key: "k3ho3d",
    server: "uid-c1",
    rank: "1",
    classes: [
     "cliptile--top"
    ],
    medal: "1",
    medalTop: true,
    name: "Клип c1",
    marks: [],
    open: "Открыть: Место 1. Клип c1",
    del: "Удалить: Место 1. Клип c1",
    replace: "Заменить: Место 1. Клип c1",
    disabled: [
     false,
     false
    ]
   },
   {
    key: "k3ho3e",
    server: "uid-c2",
    rank: "2",
    classes: [
     "is-open"
    ],
    medal: "2",
    medalTop: false,
    name: "Новое имя плитки",
    marks: [
     "cliptile__mark cliptile__mark--burned:заголовок вшит"
    ],
    open: "Открыть: Место 2. Новое имя плитки",
    del: "Удалить: Место 2. Новое имя плитки",
    replace: "Заменить: Место 2. Новое имя плитки",
    disabled: [
     false,
     false
    ]
   },
   {
    key: "k3ho3f",
    server: "uid-c3",
    rank: "3",
    classes: [],
    medal: "3",
    medalTop: false,
    name: "Клип c3",
    marks: [],
    open: "Открыть: Место 3. Клип c3",
    del: "Удалить: Место 3. Клип c3",
    replace: "Заменить: Место 3. Клип c3",
    disabled: [
     false,
     false
    ]
   }
  ],
  focus: null
 },
 pending: {
  classes: [
   "clipdeck--h",
   "clipdeck--manage",
   "clipdeck--replace"
  ],
  items: [
   {
    key: "k3ho3e",
    server: "uid-c2",
    rank: "1",
    classes: [
     "cliptile--top"
    ],
    medal: "1",
    medalTop: true,
    name: "Новое имя плитки",
    marks: [
     "cliptile__mark cliptile__mark--burned:заголовок вшит"
    ],
    open: "Открыть: Место 1. Новое имя плитки",
    del: "Удалить: Место 1. Новое имя плитки",
    replace: "Заменить: Место 1. Новое имя плитки",
    disabled: [
     false,
     false
    ]
   },
   {
    key: "k3ho3f",
    server: "uid-c3",
    rank: "2",
    classes: [],
    medal: "2",
    medalTop: false,
    name: "Клип c3",
    marks: [],
    open: "Открыть: Место 2. Клип c3",
    del: "Удалить: Место 2. Клип c3",
    replace: "Заменить: Место 2. Клип c3",
    disabled: [
     false,
     false
    ]
   }
  ],
  focus: "uid-c2:cliptile__open"
 },
 deleted: {
  classes: [
   "clipdeck--h",
   "clipdeck--manage",
   "clipdeck--replace"
  ],
  items: [
   {
    key: "k3ho3e",
    server: "uid-c2",
    rank: "1",
    classes: [
     "cliptile--top"
    ],
    medal: "1",
    medalTop: true,
    name: "Новое имя плитки",
    marks: [
     "cliptile__mark cliptile__mark--burned:заголовок вшит"
    ],
    open: "Открыть: Место 1. Новое имя плитки",
    del: "Удалить: Место 1. Новое имя плитки",
    replace: "Заменить: Место 1. Новое имя плитки",
    disabled: [
     false,
     false
    ]
   },
   {
    key: "k3ho3f",
    server: "uid-c3",
    rank: "2",
    classes: [],
    medal: "2",
    medalTop: false,
    name: "Клип c3",
    marks: [],
    open: "Открыть: Место 2. Клип c3",
    del: "Удалить: Место 2. Клип c3",
    replace: "Заменить: Место 2. Клип c3",
    disabled: [
     false,
     false
    ]
   }
  ],
  focus: "uid-c2:cliptile__open"
 }
};

test('a clip opened right after closing the window stays open', { timeout: 90_000 }, async t => {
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
      'POST /api/jobs': { status: 202, body: { job_id: 'deck-job' } },
      'GET /api/jobs/deck-job': { status: 200, body: finishedRun() },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 3, null, { timeout: 15_000 });
    // Закрытие и новое открытие в одном такте: событие close от первого
    // закрытия приходит уже после второго открытия и не должно его закрыть.
    const results = [];
    for (const key of ['uid-c1', 'uid-c2', 'uid-c3']) {
      await page.evaluate(key => {
        if (document.querySelector('#clipStage').open) document.querySelector('#clipStageClose').click();
        document.querySelector(`#clipDeck .cliptile[data-server-key="${key}"] .cliptile__open`).click();
      }, key);
      await page.waitForTimeout(150);
      results.push(await page.evaluate(() => ({ open: document.querySelector('#clipStage').open,
        clip: document.querySelector('#clipStage .clip:not([hidden])')?.dataset.serverKey ?? null })));
    }
    assert.deepEqual(results, [{ open: true, clip: 'uid-c1' }, { open: true, clip: 'uid-c2' }, { open: true, clip: 'uid-c3' }]);
    assert.deepEqual(state.errors, []);
  } finally {
    await closeBrowserSite(browser, site);
  }
});
