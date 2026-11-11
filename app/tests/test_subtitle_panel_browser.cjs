// Этап 5, порция 5.6.5б: панель субтитров в окне клипа. Сценарий записан на
// старом коде (legacy.js монтирует панель островом только в открытую карточку:
// renderSubtitlePanel, subtitlePanelCard, subtitleNotes) до того, как её стала
// рисовать сама карточка.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const LOOKS = [['resolution', '720p'], ['vertical', 'off']];
const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));

// Два топа: у момента c1 две карточки (чат и ML). Слова — у c1 и c2.
function finishedRun() {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'sp-job')
    .replaceAll('<uuid:2>', 'sp-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  reply.ranking_groups = { mode: 'chat_ml_union' };
  const ranks = { c1: [1, 2], c2: [2, null], c3: [null, 1] };
  reply.clips.forEach(clip => Object.assign(clip, {
    ranking_mode: 'chat_ml_union', chat_rank: ranks[clip.candidate_id][0], ml_rank: ranks[clip.candidate_id][1],
    ...(clip.candidate_id === 'c3' ? {} : { words: true, subtitle_lines: 4 }),
  }));
  return reply;
}

// DUMP_SUBS=<файл> записывает факты вместо сверки — так сняты ожидания ниже.
const recorded = {};
const check = (name, actual) => {
  if (process.env.DUMP_SUBS) recorded[name] = actual;
  else assert.deepEqual(actual, EXPECTED[name], name);
};

// Где стоит панель субтитров и что в ней: у каждой карточки списка.
const view = page => page.evaluate(() => Object.fromEntries([...document.querySelectorAll('#clipsList .clip')]
  .map(card => {
    const panel = card.querySelector('.clip__subs-mount .clip__subs');
    return [card.dataset.clipKey, {
      shown: !card.hidden,
      host: !!card.querySelector('.clip__subs-mount'),
      panel: panel && {
        off: panel.classList.contains('is-off'),
        pressed: [...panel.querySelectorAll('[aria-pressed="true"]')].map(el => el.dataset.subStyle || el.dataset.subPos
          || el.className),
        // Есть ли подпись, а не её слова: какие именно («речи нет» или «статичный
        // предпросмотр»), решает, запустился ли в этом браузере движок субтитров.
        note: !!panel.querySelector('.clip__subs-note')?.textContent,
        noteHidden: panel.querySelector('.clip__subs-note')?.hidden ?? null,
      },
      summary: card.querySelector('.clip__tab[data-tab="subs"] .clip__tab-val')?.textContent ?? null,
    }];
  })));

// Подпись панели и уборка после закрытия окна приходят не сразу (сверка
// субтитров с сервером, событие close): ждём, пока вид перестанет меняться.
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

test('subtitle panel: only on the open clip, the pair, the note, next and back, close and reopen', { timeout: 150_000 }, async t => {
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
      'POST /api/jobs': { status: 202, body: { job_id: 'sp-job' } },
      'GET /api/jobs/sp-job': { status: 200, body: finishedRun() },
      'GET /api/clips/subtitles': { status: 200, body: { subtitles: [] } },
      // Без движка субтитров превью просит у сервера кадр на паузе.
      'GET /api/clips/subtitles/frame': { status: 404, body: {} },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 4, null, { timeout: 15_000 });
    check('closed', await settled(page));
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="subs"]').click();
    // Речи в клипе нет (пустой ответ субтитров) — панель объясняет это.
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__subs-note')
      ?.textContent, null, { timeout: 15_000 });
    check('opened', await settled(page));

    // Стиль и положение — у пары карточек момента.
    await card.locator('.clip__subs-style[data-sub-style="marker_box"]').click();
    await card.locator('.clip__subs-pos[data-sub-pos="middle"]').click();
    check('styled', await settled(page));

    // Следующий клип — панель переходит на него; обратно — прежний выбор.
    await page.locator('#clipStageNext').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__subs-mount .clip__subs'));
    check('next', await settled(page));
    await page.locator('#clipStagePrev').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden])')?.dataset.serverKey === 'uid-c1'
      && document.querySelector('#clipStage .clip:not([hidden]) .clip__subs-mount .clip__subs'));
    check('back', await settled(page));

    // Крестик на вкладке выключает субтитры у пары.
    await card.locator('.clip__tab-x[data-tab-clear="subs"]').click();
    check('cleared', await settled(page));

    // Окно закрыто — панели нет нигде; снова открыто — выбор тот же.
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    check('closed again', await settled(page));
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open
      && document.querySelector('#clipStage .clip:not([hidden]) .clip__subs-mount .clip__subs'));
    check('reopened', await settled(page));

    // Запись — в файл: длинную строку вывод node --test режет посреди буквы.
    if (process.env.DUMP_SUBS) fs.writeFileSync(process.env.DUMP_SUBS, JSON.stringify(recorded, null, 1));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await closeBrowserSite(browser, site);
  }
});

// Записано на старом коде (legacy.js монтирует панель островом в открытую
// карточку), этап 5, порция 5.6.5б, на 4c2879d; три записи подряд совпали.
// Подпись сверяется наличием (note: true/false): в папке, где движок
// субтитров не грузится, она другими словами, а глазами панели та же.
const EXPECTED = {
 "closed": {
  "chat-k3ho3d": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Классический · Авто"
  },
  "chat-k3ho3e": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Классический · Авто"
  },
  "ml-k3ho3f": {
   "shown": false,
   "host": false,
   "panel": null,
   "summary": null
  },
  "ml-k3ho3d": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Классический · Авто"
  }
 },
 "opened": {
  "chat-k3ho3d": {
   "shown": true,
   "host": true,
   "panel": {
    "off": false,
    "pressed": [
     "clip__subs-on",
     "tiktok_classic",
     "auto"
    ],
    "note": true,
    "noteHidden": false
   },
   "summary": "Классический · Авто"
  },
  "chat-k3ho3e": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Классический · Авто"
  },
  "ml-k3ho3f": {
   "shown": false,
   "host": false,
   "panel": null,
   "summary": null
  },
  "ml-k3ho3d": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Классический · Авто"
  }
 },
 "styled": {
  "chat-k3ho3d": {
   "shown": true,
   "host": true,
   "panel": {
    "off": false,
    "pressed": [
     "clip__subs-on",
     "marker_box",
     "middle"
    ],
    "note": true,
    "noteHidden": false
   },
   "summary": "Плашка · По центру"
  },
  "chat-k3ho3e": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Классический · Авто"
  },
  "ml-k3ho3f": {
   "shown": false,
   "host": false,
   "panel": null,
   "summary": null
  },
  "ml-k3ho3d": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Плашка · По центру"
  }
 },
 "next": {
  "chat-k3ho3d": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Плашка · По центру"
  },
  "chat-k3ho3e": {
   "shown": true,
   "host": true,
   "panel": {
    "off": false,
    "pressed": [
     "clip__subs-on",
     "tiktok_classic",
     "auto"
    ],
    "note": true,
    "noteHidden": false
   },
   "summary": "Классический · Авто"
  },
  "ml-k3ho3f": {
   "shown": false,
   "host": false,
   "panel": null,
   "summary": null
  },
  "ml-k3ho3d": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Плашка · По центру"
  }
 },
 "back": {
  "chat-k3ho3d": {
   "shown": true,
   "host": true,
   "panel": {
    "off": false,
    "pressed": [
     "clip__subs-on",
     "marker_box",
     "middle"
    ],
    "note": true,
    "noteHidden": false
   },
   "summary": "Плашка · По центру"
  },
  "chat-k3ho3e": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Классический · Авто"
  },
  "ml-k3ho3f": {
   "shown": false,
   "host": false,
   "panel": null,
   "summary": null
  },
  "ml-k3ho3d": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Плашка · По центру"
  }
 },
 "cleared": {
  "chat-k3ho3d": {
   "shown": true,
   "host": true,
   "panel": {
    "off": true,
    "pressed": [
     "marker_box",
     "middle"
    ],
    "note": false,
    "noteHidden": true
   },
   "summary": ""
  },
  "chat-k3ho3e": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Классический · Авто"
  },
  "ml-k3ho3f": {
   "shown": false,
   "host": false,
   "panel": null,
   "summary": null
  },
  "ml-k3ho3d": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": ""
  }
 },
 "closed again": {
  "chat-k3ho3d": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": ""
  },
  "chat-k3ho3e": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Классический · Авто"
  },
  "ml-k3ho3f": {
   "shown": false,
   "host": false,
   "panel": null,
   "summary": null
  },
  "ml-k3ho3d": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": ""
  }
 },
 "reopened": {
  "chat-k3ho3d": {
   "shown": true,
   "host": true,
   "panel": {
    "off": true,
    "pressed": [
     "marker_box",
     "middle"
    ],
    "note": false,
    "noteHidden": true
   },
   "summary": ""
  },
  "chat-k3ho3e": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": "Классический · Авто"
  },
  "ml-k3ho3f": {
   "shown": false,
   "host": false,
   "panel": null,
   "summary": null
  },
  "ml-k3ho3d": {
   "shown": false,
   "host": true,
   "panel": null,
   "summary": ""
  }
 }
};
