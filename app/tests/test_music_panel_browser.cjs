// Этап 5, порция 5.6.5в: вкладка «Музыка» в окне клипа — каталог, выбранный
// трек, дорожка фрагмента. Сценарий записан на старом коде (legacy.js монтирует
// островами MusicCatalog, MusicLane и шапку с кнопками выбора и перерисовывает
// их после прослушивания, примерки, остановки и правки выбора) до того, как
// их стала рисовать сама карточка.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const LOOKS = [['resolution', '720p'], ['vertical', 'off']];
const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));

const TRACKS = [1, 2, 3].map(n => ({ id: `chart-${n}`, artist: 'Mira', title: `Chart ${n}`, position: n,
  preview: `/files/mp-job/audio-${n}.mp3`, tiktok: `https://www.tiktok.com/music/example-${n}` }));

// Два топа: у момента c1 две карточки (чат и ML).
function finishedRun() {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'mp-job')
    .replaceAll('<uuid:2>', 'mp-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  reply.ranking_groups = { mode: 'chat_ml_union' };
  const ranks = { c1: [1, 2], c2: [2, null], c3: [null, 1] };
  reply.clips.forEach(clip => Object.assign(clip, {
    ranking_mode: 'chat_ml_union', chat_rank: ranks[clip.candidate_id][0], ml_rank: ranks[clip.candidate_id][1],
  }));
  return reply;
}

// DUMP_MUSIC=<файл> записывает факты вместо сверки — так сняты ожидания ниже.
const recorded = {};
const check = (name, actual) => {
  if (process.env.DUMP_MUSIC) recorded[name] = actual;
  else assert.deepEqual(actual, EXPECTED[name], name);
};

// Панель «Музыка» у карточек момента c1 и у соседа c2: что видно и в каком состоянии.
const view = page => page.evaluate(() => {
  const cards = [...document.querySelectorAll('#clipsList .clip')]
    .filter(card => ['uid-c1', 'uid-c2'].includes(card.dataset.serverKey));
  return Object.fromEntries(cards.map(card => {
    const panel = card.querySelector('.clip__panel[data-tab="music"]');
    const pick = panel?.querySelector('.clip__music-pick');
    const lane = panel?.querySelector('.clip__music-lane');
    return [card.dataset.clipKey, {
      shown: !card.hidden,
      tracks: [...(panel?.querySelectorAll('.clip__track') || [])].map(track => [track.dataset.trackId,
        track.className, track.querySelector('.clip__track-pick')?.getAttribute('aria-pressed') ?? null]),
      pickHidden: pick ? pick.hidden : null,
      pickName: pick?.querySelector('.clip__music-pick-name')?.textContent ?? null,
      controls: [...(pick?.querySelectorAll('input, button, a') || [])].map(el => [
        el.dataset.music || el.dataset.musicOut || el.className, el.type === 'checkbox' ? el.checked : el.value ?? null,
        el.getAttribute('aria-pressed'), el.disabled ?? null, el.getAttribute('href')]),
      outs: [...(pick?.querySelectorAll('[data-music-out]') || [])].map(el => [el.dataset.musicOut, el.textContent]),
      lane: lane && { state: lane.dataset.state ?? null, text: lane.textContent.replace(/\s+/g, ' ').trim() },
      summary: card.querySelector('.clip__tab[data-tab="music"] .clip__tab-val')?.textContent ?? null,
    }];
  }));
});

// Плеер, остановка и перерисовка после неё приходят не сразу: ждём, пока вид
// перестанет меняться.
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

test('music panel: catalog, listen, pick, try on, solo, burn and volume, close and reopen, unpick', { timeout: 150_000 }, async t => {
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
    // Звук без сети и без настоящего проигрывания: превью Deezer здесь не нужно.
    await page.addInitScript(() => {
      window.Audio = class PreviewAudio extends EventTarget {
        constructor() { super(); this.src = ''; this.currentTime = 0; this.volume = 1; this.paused = true; }
        play() { this.paused = false; this.dispatchEvent(new Event('playing')); return Promise.resolve(); }
        pause() { this.paused = true; }
      };
    });
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'mp-job' } },
      'GET /api/jobs/mp-job': { status: 200, body: finishedRun() },
      'GET /api/music/trends': { status: 200, body: { tracks: TRACKS, burn: true, full: false, stale: false } },
      'GET /api/music/peaks/chart-1': { status: 200, body: { duration: 30, peaks: [0.2, 0.8, 0.4] } },
      'GET /api/music/peaks/chart-2': { status: 200, body: { duration: 30, peaks: [0.5, 0.3, 0.9] } },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 4, null, { timeout: 15_000 });
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    const track = id => card.locator(`.clip__track[data-track-id="${id}"]`);
    await card.locator('.clip__tab[data-tab="music"]').click();
    await track('chart-1').waitFor();
    check('catalog', await settled(page));

    // Прослушать трек из каталога и остановить.
    await track('chart-2').locator('.clip__track-play').click();
    check('listening', await settled(page));
    await track('chart-2').locator('.clip__track-play').click();
    check('listen stopped', await settled(page));

    // Выбрать трек: появляется выбор и дорожка фрагмента.
    await track('chart-1').locator('.clip__track-pick').click();
    await card.locator('.clip__music-lane[data-state="ready"]').waitFor();
    check('picked', await settled(page));

    // Примерить на клип и остановить; послушать фрагмент и остановить.
    await card.locator('.clip__music-try').click();
    check('trying', await settled(page));
    await card.locator('.clip__music-try').click();
    check('try stopped', await settled(page));
    await card.locator('.clip__music-solo').click();
    check('solo', await settled(page));
    await card.locator('.clip__music-solo').click();
    check('solo stopped', await settled(page));

    // Не вшивать трек, громкости.
    await card.locator('.clip__music-burn').click();
    await card.locator('[data-music="volume"]').fill('0.4');
    await card.locator('[data-music="clipVolume"]').fill('0.6');
    check('mixed', await settled(page));

    // Примерка играет — закрытое окно её останавливает; снова открыто — выбор тот же.
    await card.locator('.clip__music-try').click();
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    check('closed while trying', await settled(page));
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    check('reopened', await settled(page));

    // Другой трек наследует громкости; повторный щелчок снимает выбор.
    await track('chart-2').locator('.clip__track-pick').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__music-pick-name')
      ?.textContent === 'Mira — Chart 2');
    check('another pick', await settled(page));
    await track('chart-2').locator('.clip__track-pick').click();
    check('unpicked', await settled(page));

    // Запись — в файл: длинную строку вывод node --test режет посреди буквы.
    if (process.env.DUMP_MUSIC) fs.writeFileSync(process.env.DUMP_MUSIC, JSON.stringify(recorded, null, 1));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await closeBrowserSite(browser, site);
  }
});

// Записано на старом коде (legacy.js монтирует панели музыки островами), этап
// 5, порция 5.6.5в, на 4fbcd9d; три записи подряд совпали.
const EXPECTED = {
 "catalog": {
  "chat-k3ho3d": {
   "shown": true,
   "tracks": [
    [
     "chart-1",
     "clip__track",
     "false"
    ],
    [
     "chart-2",
     "clip__track",
     "false"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 },
 "listening": {
  "chat-k3ho3d": {
   "shown": true,
   "tracks": [
    [
     "chart-1",
     "clip__track",
     "false"
    ],
    [
     "chart-2",
     "clip__track is-playing",
     "false"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 },
 "listen stopped": {
  "chat-k3ho3d": {
   "shown": true,
   "tracks": [
    [
     "chart-1",
     "clip__track",
     "false"
    ],
    [
     "chart-2",
     "clip__track",
     "false"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 },
 "picked": {
  "chat-k3ho3d": {
   "shown": true,
   "tracks": [
    [
     "chart-1",
     "clip__track is-picked",
     "true"
    ],
    [
     "chart-2",
     "clip__track",
     "false"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": false,
   "pickName": "Mira — Chart 1",
   "controls": [
    [
     "volume",
     "0.6",
     null,
     false,
     null
    ],
    [
     "clipVolume",
     "1",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-try",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-tiktok",
     null,
     null,
     null,
     "https://www.tiktok.com/music/example-1"
    ],
    [
     "clip__ghost clip__music-copy",
     "",
     null,
     false,
     null
    ],
    [
     "vh",
     true,
     null,
     false,
     null
    ]
   ],
   "outs": [
    [
     "volume",
     "60%"
    ],
    [
     "clipVolume",
     "100%"
    ],
    [
     "start",
     "0:00.0–0:30.0 / 0:30"
    ],
    [
     "offset",
     "0:00.0–0:30.0"
    ],
    [
     "app",
     "В приложении выставьте так же: добавленный звук 60%, исходный 100%."
    ]
   ],
   "lane": {
    "state": "ready",
    "text": ""
   },
   "summary": "Mira — Chart 1"
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 },
 "trying": {
  "chat-k3ho3d": {
   "shown": true,
   "tracks": [
    [
     "chart-1",
     "clip__track is-picked",
     "true"
    ],
    [
     "chart-2",
     "clip__track",
     "false"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": false,
   "pickName": "Mira — Chart 1",
   "controls": [
    [
     "volume",
     "0.6",
     null,
     false,
     null
    ],
    [
     "clipVolume",
     "1",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-try is-active",
     "",
     "true",
     false,
     null
    ],
    [
     "clip__ghost clip__music-tiktok",
     null,
     null,
     null,
     "https://www.tiktok.com/music/example-1"
    ],
    [
     "clip__ghost clip__music-copy",
     "",
     null,
     false,
     null
    ],
    [
     "vh",
     true,
     null,
     false,
     null
    ]
   ],
   "outs": [
    [
     "volume",
     "60%"
    ],
    [
     "clipVolume",
     "100%"
    ],
    [
     "start",
     "0:00.0–0:30.0 / 0:30"
    ],
    [
     "offset",
     "0:00.0–0:30.0"
    ],
    [
     "app",
     "В приложении выставьте так же: добавленный звук 60%, исходный 100%."
    ]
   ],
   "lane": {
    "state": "ready",
    "text": ""
   },
   "summary": "Mira — Chart 1"
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 },
 "try stopped": {
  "chat-k3ho3d": {
   "shown": true,
   "tracks": [
    [
     "chart-1",
     "clip__track is-picked",
     "true"
    ],
    [
     "chart-2",
     "clip__track",
     "false"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": false,
   "pickName": "Mira — Chart 1",
   "controls": [
    [
     "volume",
     "0.6",
     null,
     false,
     null
    ],
    [
     "clipVolume",
     "1",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-try",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-tiktok",
     null,
     null,
     null,
     "https://www.tiktok.com/music/example-1"
    ],
    [
     "clip__ghost clip__music-copy",
     "",
     null,
     false,
     null
    ],
    [
     "vh",
     true,
     null,
     false,
     null
    ]
   ],
   "outs": [
    [
     "volume",
     "60%"
    ],
    [
     "clipVolume",
     "100%"
    ],
    [
     "start",
     "0:00.0–0:30.0 / 0:30"
    ],
    [
     "offset",
     "0:00.0–0:30.0"
    ],
    [
     "app",
     "В приложении выставьте так же: добавленный звук 60%, исходный 100%."
    ]
   ],
   "lane": {
    "state": "ready",
    "text": ""
   },
   "summary": "Mira — Chart 1"
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 },
 "solo": {
  "chat-k3ho3d": {
   "shown": true,
   "tracks": [
    [
     "chart-1",
     "clip__track is-picked",
     "true"
    ],
    [
     "chart-2",
     "clip__track",
     "false"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": false,
   "pickName": "Mira — Chart 1",
   "controls": [
    [
     "volume",
     "0.6",
     null,
     false,
     null
    ],
    [
     "clipVolume",
     "1",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo is-active",
     "",
     "true",
     false,
     null
    ],
    [
     "clip__ghost clip__music-try",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-tiktok",
     null,
     null,
     null,
     "https://www.tiktok.com/music/example-1"
    ],
    [
     "clip__ghost clip__music-copy",
     "",
     null,
     false,
     null
    ],
    [
     "vh",
     true,
     null,
     false,
     null
    ]
   ],
   "outs": [
    [
     "volume",
     "60%"
    ],
    [
     "clipVolume",
     "100%"
    ],
    [
     "start",
     "0:00.0–0:30.0 / 0:30"
    ],
    [
     "offset",
     "0:00.0–0:30.0"
    ],
    [
     "app",
     "В приложении выставьте так же: добавленный звук 60%, исходный 100%."
    ]
   ],
   "lane": {
    "state": "ready",
    "text": ""
   },
   "summary": "Mira — Chart 1"
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 },
 "solo stopped": {
  "chat-k3ho3d": {
   "shown": true,
   "tracks": [
    [
     "chart-1",
     "clip__track is-picked",
     "true"
    ],
    [
     "chart-2",
     "clip__track",
     "false"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": false,
   "pickName": "Mira — Chart 1",
   "controls": [
    [
     "volume",
     "0.6",
     null,
     false,
     null
    ],
    [
     "clipVolume",
     "1",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-try",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-tiktok",
     null,
     null,
     null,
     "https://www.tiktok.com/music/example-1"
    ],
    [
     "clip__ghost clip__music-copy",
     "",
     null,
     false,
     null
    ],
    [
     "vh",
     true,
     null,
     false,
     null
    ]
   ],
   "outs": [
    [
     "volume",
     "60%"
    ],
    [
     "clipVolume",
     "100%"
    ],
    [
     "start",
     "0:00.0–0:30.0 / 0:30"
    ],
    [
     "offset",
     "0:00.0–0:30.0"
    ],
    [
     "app",
     "В приложении выставьте так же: добавленный звук 60%, исходный 100%."
    ]
   ],
   "lane": {
    "state": "ready",
    "text": ""
   },
   "summary": "Mira — Chart 1"
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 },
 "mixed": {
  "chat-k3ho3d": {
   "shown": true,
   "tracks": [
    [
     "chart-1",
     "clip__track is-picked",
     "true"
    ],
    [
     "chart-2",
     "clip__track",
     "false"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": false,
   "pickName": "Mira — Chart 1",
   "controls": [
    [
     "volume",
     "0.4",
     null,
     false,
     null
    ],
    [
     "clipVolume",
     "0.6",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-try",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-tiktok",
     null,
     null,
     null,
     "https://www.tiktok.com/music/example-1"
    ],
    [
     "clip__ghost clip__music-copy",
     "",
     null,
     false,
     null
    ],
    [
     "vh",
     false,
     null,
     false,
     null
    ]
   ],
   "outs": [
    [
     "volume",
     "40%"
    ],
    [
     "clipVolume",
     "60%"
    ],
    [
     "start",
     "0:00.0–0:30.0 / 0:30"
    ],
    [
     "offset",
     "0:00.0–0:30.0"
    ],
    [
     "app",
     "В приложении выставьте так же: добавленный звук 40%, исходный 60%."
    ]
   ],
   "lane": {
    "state": "ready",
    "text": ""
   },
   "summary": "Mira — Chart 1"
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 },
 "closed while trying": {
  "chat-k3ho3d": {
   "shown": false,
   "tracks": [
    [
     "chart-1",
     "clip__track is-picked",
     "true"
    ],
    [
     "chart-2",
     "clip__track",
     "false"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": false,
   "pickName": "Mira — Chart 1",
   "controls": [
    [
     "volume",
     "0.4",
     null,
     false,
     null
    ],
    [
     "clipVolume",
     "0.6",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-try",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-tiktok",
     null,
     null,
     null,
     "https://www.tiktok.com/music/example-1"
    ],
    [
     "clip__ghost clip__music-copy",
     "",
     null,
     false,
     null
    ],
    [
     "vh",
     false,
     null,
     false,
     null
    ]
   ],
   "outs": [
    [
     "volume",
     "40%"
    ],
    [
     "clipVolume",
     "60%"
    ],
    [
     "start",
     "0:00.0–0:30.0 / 0:30"
    ],
    [
     "offset",
     "0:00.0–0:30.0"
    ],
    [
     "app",
     "В приложении выставьте так же: добавленный звук 40%, исходный 60%."
    ]
   ],
   "lane": {
    "state": "ready",
    "text": ""
   },
   "summary": "Mira — Chart 1"
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 },
 "reopened": {
  "chat-k3ho3d": {
   "shown": true,
   "tracks": [
    [
     "chart-1",
     "clip__track is-picked",
     "true"
    ],
    [
     "chart-2",
     "clip__track",
     "false"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": false,
   "pickName": "Mira — Chart 1",
   "controls": [
    [
     "volume",
     "0.4",
     null,
     false,
     null
    ],
    [
     "clipVolume",
     "0.6",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-try",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-tiktok",
     null,
     null,
     null,
     "https://www.tiktok.com/music/example-1"
    ],
    [
     "clip__ghost clip__music-copy",
     "",
     null,
     false,
     null
    ],
    [
     "vh",
     false,
     null,
     false,
     null
    ]
   ],
   "outs": [
    [
     "volume",
     "40%"
    ],
    [
     "clipVolume",
     "60%"
    ],
    [
     "start",
     "0:00.0–0:30.0 / 0:30"
    ],
    [
     "offset",
     "0:00.0–0:30.0"
    ],
    [
     "app",
     "В приложении выставьте так же: добавленный звук 40%, исходный 60%."
    ]
   ],
   "lane": {
    "state": "ready",
    "text": ""
   },
   "summary": "Mira — Chart 1"
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 },
 "another pick": {
  "chat-k3ho3d": {
   "shown": true,
   "tracks": [
    [
     "chart-1",
     "clip__track",
     "false"
    ],
    [
     "chart-2",
     "clip__track is-picked",
     "true"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": false,
   "pickName": "Mira — Chart 2",
   "controls": [
    [
     "volume",
     "0.4",
     null,
     false,
     null
    ],
    [
     "clipVolume",
     "0.6",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-try",
     "",
     "false",
     false,
     null
    ],
    [
     "clip__ghost clip__music-tiktok",
     null,
     null,
     null,
     "https://www.tiktok.com/music/example-2"
    ],
    [
     "clip__ghost clip__music-copy",
     "",
     null,
     false,
     null
    ],
    [
     "vh",
     true,
     null,
     false,
     null
    ]
   ],
   "outs": [
    [
     "volume",
     "40%"
    ],
    [
     "clipVolume",
     "60%"
    ],
    [
     "start",
     "0:00.0–0:30.0 / 0:30"
    ],
    [
     "offset",
     "0:00.0–0:30.0"
    ],
    [
     "app",
     "В приложении выставьте так же: добавленный звук 40%, исходный 60%."
    ]
   ],
   "lane": {
    "state": "ready",
    "text": ""
   },
   "summary": "Mira — Chart 2"
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 },
 "unpicked": {
  "chat-k3ho3d": {
   "shown": true,
   "tracks": [
    [
     "chart-1",
     "clip__track",
     "false"
    ],
    [
     "chart-2",
     "clip__track",
     "false"
    ],
    [
     "chart-3",
     "clip__track",
     "false"
    ]
   ],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "chat-k3ho3e": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  },
  "ml-k3ho3d": {
   "shown": false,
   "tracks": [],
   "pickHidden": true,
   "pickName": null,
   "controls": [
    [
     "clip__ghost clip__music-drop",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-step",
     "",
     null,
     false,
     null
    ],
    [
     "clip__ghost clip__music-solo",
     "",
     "false",
     false,
     null
    ]
   ],
   "outs": [
    [
     "start",
     ""
    ],
    [
     "offset",
     ""
    ]
   ],
   "lane": {
    "state": "loading",
    "text": ""
   },
   "summary": ""
  }
 }
};
