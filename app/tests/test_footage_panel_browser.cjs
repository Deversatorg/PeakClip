// Этап 5, порция 5.6.5г: вкладка «Вставка» в окне клипа — библиотека, выбранный
// ролик и подпись о том, что вшито. Сценарий записан на старом коде (legacy.js
// монтирует островами FootageCatalog и FootageSelection и пишет подпись в
// .clip__foot-state сам) до того, как панель стала рисовать сама карточка.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const LOOKS = [['resolution', '720p'], ['vertical', 'off']];
const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', 'base64');

const ITEMS = [
  { id: 'preset-1', title: 'Rain Loop', category: 'games', kind: 'preset', media_type: 'video', duration: 18, ready: true, has_audio: true },
  { id: 'preset-2', title: 'Soap Cut', category: 'satisfying', kind: 'preset', media_type: 'video', duration: 22, ready: true, has_audio: false },
  { id: 'own-1', title: 'My Loop', category: 'own', kind: 'own', media_type: 'video', duration: 10, ready: true, has_audio: true },
];

// Два топа: у момента c1 две карточки (чат и ML); у c1 есть вертикаль.
function finishedRun() {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'fp-job')
    .replaceAll('<uuid:2>', 'fp-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  reply.ranking_groups = { mode: 'chat_ml_union' };
  const ranks = { c1: [1, 2], c2: [2, null], c3: [null, 1] };
  reply.clips.forEach(clip => Object.assign(clip, {
    ranking_mode: 'chat_ml_union', chat_rank: ranks[clip.candidate_id][0], ml_rank: ranks[clip.candidate_id][1],
    ...(clip.candidate_id === 'c1' ? { vertical_url: '/files/fp-job/vertical.mp4', vertical_mode: 'split' } : {}),
  }));
  return reply;
}

// Ответ прожига: в файле теперь вставка.
const burned = { ok: true, version_id: 'v2', active_version: 'v2', title: 'Клип c1',
  versions: [{ id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: false, title: 'Клип c1' },
    { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: true, title: 'Клип c1' }],
  url: '/files/fp-job/v2.mp4', vertical_url: '/files/fp-job/v2_vertical.mp4', subtitle_url: null,
  music: null, footage: { id: 'preset-1' }, color_grade: null, title_style: null, restored: false };

// DUMP_FOOT=<файл> записывает факты вместо сверки — так сняты ожидания ниже.
const recorded = {};
const check = (name, actual) => {
  if (process.env.DUMP_FOOT) recorded[name] = actual;
  else assert.deepEqual(actual, EXPECTED[name], name);
};

// Вкладка «Вставка» у карточек момента c1 и у соседа c2.
const view = page => page.evaluate(() => {
  const cards = [...document.querySelectorAll('#clipsList .clip')]
    .filter(card => ['uid-c1', 'uid-c2'].includes(card.dataset.serverKey));
  return Object.fromEntries(cards.map(card => {
    const panel = card.querySelector('.clip__footpanel');
    const pick = panel?.querySelector('.clip__foot-pick');
    return [card.dataset.clipKey, {
      shown: !card.hidden,
      vertical: panel?.dataset.vertical ?? null,
      text: panel && !panel.querySelector('.clip__foot-pick-mount') ? panel.textContent : null,
      pick: pick && { hidden: pick.hidden,
        name: pick.querySelector('.clip__foot-pick-name')?.textContent ?? null,
        controls: [...pick.querySelectorAll('input, button')].map(el => [el.dataset.foot || el.dataset.position
          || el.className, el.type === 'checkbox' ? el.checked : el.value, el.getAttribute('aria-pressed')]) },
      state: panel?.querySelector('.clip__foot-state')?.textContent ?? null,
      chips: [...(panel?.querySelectorAll('.clip__foot-chip') || [])].map(chip => [chip.dataset.cat,
        chip.getAttribute('aria-pressed')]),
      tiles: [...(panel?.querySelectorAll('.clip__foot-tilebtn') || [])].map(tile => [tile.dataset.footId,
        tile.getAttribute('aria-pressed')]),
      status: panel?.querySelector('.clip__foot-status')?.textContent ?? null,
      preview: card.querySelector('.clip__preview-box')?.classList.contains('has-footage') ?? null,
      summary: card.querySelector('.clip__tab[data-tab="footage"] .clip__tab-val')?.textContent ?? null,
    }];
  }));
});

// Плитки, подпись и уборка после закрытия окна приходят не сразу: ждём, пока
// вид перестанет меняться.
async function settled(page) {
  let last = null;
  for (let same = 0, i = 0; same < 5 && i < 100; i++) {
    const now = JSON.stringify(await view(page));
    same = now === last ? same + 1 : 0;
    last = now;
    await new Promise(resolve => setTimeout(resolve, 150));
  }
  return JSON.parse(last);
}

test('footage panel: library, pick and layout, burned note, removed note, another pick, close and reopen', { timeout: 150_000 }, async t => {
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
      'POST /api/jobs': { status: 202, body: { job_id: 'fp-job' } },
      'GET /api/jobs/fp-job': { status: 200, body: finishedRun() },
      'GET /api/footage': { status: 200, body: { upload_mb: 500, links: false, items: ITEMS } },
      'POST /api/clips/rerender-title': { status: 200, body: burned },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await page.route('**/api/footage/*/{thumb,preview,teaser}', route => route.fulfill({ status: 200,
      contentType: route.request().url().endsWith('/thumb') ? 'image/png' : 'video/mp4',
      body: route.request().url().endsWith('/thumb') ? PNG : VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 4, null, { timeout: 15_000 });
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="footage"]').click();
    await card.locator('.clip__foot-chip[data-cat="all"]').click();
    await card.locator('.clip__foot-tilebtn[data-foot-id="preset-1"]').waitFor();
    check('library', await settled(page));

    // Выбор ролика и раскладка.
    await card.locator('.clip__foot-tilebtn[data-foot-id="preset-1"]').click();
    await card.locator('.clip__foot-posbtn[data-position="top"]').click();
    await card.locator('[data-foot="share"]').fill('0.5');
    check('picked', await settled(page));

    // Вшили — подпись «уже вшита»; убрали — «убрана, но в файле ещё есть».
    await card.locator('.clip__title-input').press('Control+Enter');
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__foot-state')?.textContent);
    check('burned', await settled(page));
    await card.locator('.clip__tab-x[data-tab-clear="footage"]').click();
    check('removed', await settled(page));

    // Другой ролик; окно закрыто и снова открыто — выбор тот же.
    await card.locator('.clip__foot-chip[data-cat="own"]').click();
    await card.locator('.clip__foot-tilebtn[data-foot-id="own-1"]').click();
    check('own pick', await settled(page));
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    check('reopened', await settled(page));

    // Запись — в файл: длинную строку вывод node --test режет посреди буквы.
    if (process.env.DUMP_FOOT) fs.writeFileSync(process.env.DUMP_FOOT, JSON.stringify(recorded, null, 1));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await closeBrowserSite(browser, site);
  }
});

// Записано на старом коде (legacy.js монтирует панель вставки островами), этап
// 5, порция 5.6.5г, на b9d5ccc; три записи подряд совпали.
const EXPECTED = {
 "library": {
  "chat-k3ho3d": {
   "shown": true,
   "vertical": "1",
   "text": null,
   "pick": {
    "hidden": true,
    "name": "",
    "controls": [
     [
      "bottom",
      "",
      "false"
     ],
     [
      "top",
      "",
      "false"
     ],
     [
      "share",
      "0.3",
      null
     ],
     [
      "scale",
      "0.5",
      null
     ],
     [
      "focus",
      "0",
      null
     ],
     [
      "start",
      "0",
      null
     ],
     [
      "volume",
      "0",
      null
     ],
     [
      "clip__ghost clip__foot-remove",
      "",
      null
     ]
    ]
   },
   "state": "",
   "chips": [
    [
     "all",
     "true"
    ],
    [
     "games",
     "false"
    ],
    [
     "own",
     "false"
    ]
   ],
   "tiles": [
    [
     "preset-1",
     "false"
    ],
    [
     "preset-2",
     "false"
    ],
    [
     "own-1",
     "false"
    ],
    [
     null,
     null
    ]
   ],
   "status": "",
   "preview": false,
   "summary": ""
  },
  "chat-k3ho3e": {
   "shown": false,
   "vertical": "0",
   "text": "У этого клипа нет вертикальной версии 9:16, а вставка ложится только на неё. Сделайте её во вкладке «Кадр 9:16».",
   "pick": null,
   "state": null,
   "chips": [],
   "tiles": [],
   "status": null,
   "preview": false,
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "vertical": "1",
   "text": null,
   "pick": {
    "hidden": true,
    "name": "",
    "controls": [
     [
      "bottom",
      "",
      "false"
     ],
     [
      "top",
      "",
      "false"
     ],
     [
      "share",
      "0.3",
      null
     ],
     [
      "scale",
      "0.5",
      null
     ],
     [
      "focus",
      "0",
      null
     ],
     [
      "start",
      "0",
      null
     ],
     [
      "volume",
      "0",
      null
     ],
     [
      "clip__ghost clip__foot-remove",
      "",
      null
     ]
    ]
   },
   "state": "",
   "chips": [
    [
     "all",
     "true"
    ],
    [
     "own",
     "false"
    ]
   ],
   "tiles": [],
   "status": "",
   "preview": false,
   "summary": ""
  }
 },
 "picked": {
  "chat-k3ho3d": {
   "shown": true,
   "vertical": "1",
   "text": null,
   "pick": {
    "hidden": false,
    "name": "Rain Loop",
    "controls": [
     [
      "bottom",
      "",
      "false"
     ],
     [
      "top",
      "",
      "true"
     ],
     [
      "share",
      "0.5",
      null
     ],
     [
      "scale",
      "1",
      null
     ],
     [
      "focus",
      "0.5",
      null
     ],
     [
      "start",
      "0",
      null
     ],
     [
      "volume",
      "0",
      null
     ],
     [
      "clip__ghost clip__foot-remove",
      "",
      null
     ]
    ]
   },
   "state": "",
   "chips": [
    [
     "all",
     "true"
    ],
    [
     "games",
     "false"
    ],
    [
     "own",
     "false"
    ]
   ],
   "tiles": [
    [
     "preset-1",
     "true"
    ],
    [
     "preset-2",
     "false"
    ],
    [
     "own-1",
     "false"
    ],
    [
     null,
     null
    ]
   ],
   "status": "",
   "preview": true,
   "summary": "Rain Loop · сверху 50%"
  },
  "chat-k3ho3e": {
   "shown": false,
   "vertical": "0",
   "text": "У этого клипа нет вертикальной версии 9:16, а вставка ложится только на неё. Сделайте её во вкладке «Кадр 9:16».",
   "pick": null,
   "state": null,
   "chips": [],
   "tiles": [],
   "status": null,
   "preview": false,
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "vertical": "1",
   "text": null,
   "pick": {
    "hidden": true,
    "name": "",
    "controls": [
     [
      "bottom",
      "",
      "false"
     ],
     [
      "top",
      "",
      "false"
     ],
     [
      "share",
      "0.3",
      null
     ],
     [
      "scale",
      "0.5",
      null
     ],
     [
      "focus",
      "0",
      null
     ],
     [
      "start",
      "0",
      null
     ],
     [
      "volume",
      "0",
      null
     ],
     [
      "clip__ghost clip__foot-remove",
      "",
      null
     ]
    ]
   },
   "state": "",
   "chips": [
    [
     "all",
     "true"
    ],
    [
     "own",
     "false"
    ]
   ],
   "tiles": [],
   "status": "",
   "preview": false,
   "summary": ""
  }
 },
 "burned": {
  "chat-k3ho3d": {
   "shown": true,
   "vertical": "1",
   "text": null,
   "pick": {
    "hidden": false,
    "name": "Rain Loop",
    "controls": [
     [
      "bottom",
      "",
      "false"
     ],
     [
      "top",
      "",
      "true"
     ],
     [
      "share",
      "0.5",
      null
     ],
     [
      "scale",
      "1",
      null
     ],
     [
      "focus",
      "0.5",
      null
     ],
     [
      "start",
      "0",
      null
     ],
     [
      "volume",
      "0",
      null
     ],
     [
      "clip__ghost clip__foot-remove",
      "",
      null
     ]
    ]
   },
   "state": "Эта вставка уже вшита в файл.",
   "chips": [
    [
     "all",
     "true"
    ],
    [
     "games",
     "false"
    ],
    [
     "own",
     "false"
    ]
   ],
   "tiles": [
    [
     "preset-1",
     "true"
    ],
    [
     "preset-2",
     "false"
    ],
    [
     "own-1",
     "false"
    ],
    [
     null,
     null
    ]
   ],
   "status": "",
   "preview": false,
   "summary": "Rain Loop · сверху 50%"
  },
  "chat-k3ho3e": {
   "shown": false,
   "vertical": "0",
   "text": "У этого клипа нет вертикальной версии 9:16, а вставка ложится только на неё. Сделайте её во вкладке «Кадр 9:16».",
   "pick": null,
   "state": null,
   "chips": [],
   "tiles": [],
   "status": null,
   "preview": false,
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "vertical": "1",
   "text": null,
   "pick": {
    "hidden": true,
    "name": "",
    "controls": [
     [
      "bottom",
      "",
      "false"
     ],
     [
      "top",
      "",
      "false"
     ],
     [
      "share",
      "0.3",
      null
     ],
     [
      "scale",
      "0.5",
      null
     ],
     [
      "focus",
      "0",
      null
     ],
     [
      "start",
      "0",
      null
     ],
     [
      "volume",
      "0",
      null
     ],
     [
      "clip__ghost clip__foot-remove",
      "",
      null
     ]
    ]
   },
   "state": "",
   "chips": [
    [
     "all",
     "true"
    ],
    [
     "own",
     "false"
    ]
   ],
   "tiles": [],
   "status": "",
   "preview": false,
   "summary": ""
  }
 },
 "removed": {
  "chat-k3ho3d": {
   "shown": true,
   "vertical": "1",
   "text": null,
   "pick": {
    "hidden": true,
    "name": "",
    "controls": [
     [
      "bottom",
      "",
      "false"
     ],
     [
      "top",
      "",
      "false"
     ],
     [
      "share",
      "0.3",
      null
     ],
     [
      "scale",
      "0.5",
      null
     ],
     [
      "focus",
      "0",
      null
     ],
     [
      "start",
      "0",
      null
     ],
     [
      "volume",
      "0",
      null
     ],
     [
      "clip__ghost clip__foot-remove",
      "",
      null
     ]
    ]
   },
   "state": "Вставка убрана, но в файле она ещё есть. Нажмите «Вшить в MP4», чтобы убрать её из видео.",
   "chips": [
    [
     "all",
     "true"
    ],
    [
     "games",
     "false"
    ],
    [
     "own",
     "false"
    ]
   ],
   "tiles": [
    [
     "preset-1",
     "false"
    ],
    [
     "preset-2",
     "false"
    ],
    [
     "own-1",
     "false"
    ],
    [
     null,
     null
    ]
   ],
   "status": "",
   "preview": false,
   "summary": ""
  },
  "chat-k3ho3e": {
   "shown": false,
   "vertical": "0",
   "text": "У этого клипа нет вертикальной версии 9:16, а вставка ложится только на неё. Сделайте её во вкладке «Кадр 9:16».",
   "pick": null,
   "state": null,
   "chips": [],
   "tiles": [],
   "status": null,
   "preview": false,
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "vertical": "1",
   "text": null,
   "pick": {
    "hidden": true,
    "name": "",
    "controls": [
     [
      "bottom",
      "",
      "false"
     ],
     [
      "top",
      "",
      "false"
     ],
     [
      "share",
      "0.3",
      null
     ],
     [
      "scale",
      "0.5",
      null
     ],
     [
      "focus",
      "0",
      null
     ],
     [
      "start",
      "0",
      null
     ],
     [
      "volume",
      "0",
      null
     ],
     [
      "clip__ghost clip__foot-remove",
      "",
      null
     ]
    ]
   },
   "state": "",
   "chips": [
    [
     "all",
     "true"
    ],
    [
     "own",
     "false"
    ]
   ],
   "tiles": [],
   "status": "",
   "preview": false,
   "summary": ""
  }
 },
 "own pick": {
  "chat-k3ho3d": {
   "shown": true,
   "vertical": "1",
   "text": null,
   "pick": {
    "hidden": false,
    "name": "My Loop",
    "controls": [
     [
      "bottom",
      "",
      "true"
     ],
     [
      "top",
      "",
      "false"
     ],
     [
      "share",
      "0.45",
      null
     ],
     [
      "scale",
      "1",
      null
     ],
     [
      "focus",
      "0.5",
      null
     ],
     [
      "start",
      "0",
      null
     ],
     [
      "volume",
      "0",
      null
     ],
     [
      "clip__ghost clip__foot-remove",
      "",
      null
     ]
    ]
   },
   "state": "",
   "chips": [
    [
     "all",
     "false"
    ],
    [
     "games",
     "false"
    ],
    [
     "own",
     "true"
    ]
   ],
   "tiles": [
    [
     "own-1",
     "true"
    ]
   ],
   "status": "",
   "preview": true,
   "summary": "My Loop · снизу 45%"
  },
  "chat-k3ho3e": {
   "shown": false,
   "vertical": "0",
   "text": "У этого клипа нет вертикальной версии 9:16, а вставка ложится только на неё. Сделайте её во вкладке «Кадр 9:16».",
   "pick": null,
   "state": null,
   "chips": [],
   "tiles": [],
   "status": null,
   "preview": false,
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "vertical": "1",
   "text": null,
   "pick": {
    "hidden": true,
    "name": "",
    "controls": [
     [
      "bottom",
      "",
      "false"
     ],
     [
      "top",
      "",
      "false"
     ],
     [
      "share",
      "0.3",
      null
     ],
     [
      "scale",
      "0.5",
      null
     ],
     [
      "focus",
      "0",
      null
     ],
     [
      "start",
      "0",
      null
     ],
     [
      "volume",
      "0",
      null
     ],
     [
      "clip__ghost clip__foot-remove",
      "",
      null
     ]
    ]
   },
   "state": "",
   "chips": [
    [
     "all",
     "true"
    ],
    [
     "own",
     "false"
    ]
   ],
   "tiles": [],
   "status": "",
   "preview": false,
   "summary": ""
  }
 },
 "reopened": {
  "chat-k3ho3d": {
   "shown": true,
   "vertical": "1",
   "text": null,
   "pick": {
    "hidden": false,
    "name": "My Loop",
    "controls": [
     [
      "bottom",
      "",
      "true"
     ],
     [
      "top",
      "",
      "false"
     ],
     [
      "share",
      "0.45",
      null
     ],
     [
      "scale",
      "1",
      null
     ],
     [
      "focus",
      "0.5",
      null
     ],
     [
      "start",
      "0",
      null
     ],
     [
      "volume",
      "0",
      null
     ],
     [
      "clip__ghost clip__foot-remove",
      "",
      null
     ]
    ]
   },
   "state": "",
   "chips": [
    [
     "all",
     "false"
    ],
    [
     "games",
     "false"
    ],
    [
     "own",
     "true"
    ]
   ],
   "tiles": [
    [
     "own-1",
     "true"
    ]
   ],
   "status": "",
   "preview": true,
   "summary": "My Loop · снизу 45%"
  },
  "chat-k3ho3e": {
   "shown": false,
   "vertical": "0",
   "text": "У этого клипа нет вертикальной версии 9:16, а вставка ложится только на неё. Сделайте её во вкладке «Кадр 9:16».",
   "pick": null,
   "state": null,
   "chips": [],
   "tiles": [],
   "status": null,
   "preview": false,
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "vertical": "1",
   "text": null,
   "pick": {
    "hidden": true,
    "name": "",
    "controls": [
     [
      "bottom",
      "",
      "false"
     ],
     [
      "top",
      "",
      "false"
     ],
     [
      "share",
      "0.3",
      null
     ],
     [
      "scale",
      "0.5",
      null
     ],
     [
      "focus",
      "0",
      null
     ],
     [
      "start",
      "0",
      null
     ],
     [
      "volume",
      "0",
      null
     ],
     [
      "clip__ghost clip__foot-remove",
      "",
      null
     ]
    ]
   },
   "state": "",
   "chips": [
    [
     "all",
     "true"
    ],
    [
     "own",
     "false"
    ]
   ],
   "tiles": [],
   "status": "",
   "preview": false,
   "summary": ""
  }
 }
};
