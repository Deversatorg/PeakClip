// Этап 5, порция 5.5г: дорезка и замена клипов. Сценарий записан на старом
// коде (legacy.js держит дорезку, операции и опрос) до выноса в модуль.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const LOOKS = [['resolution', '720p'], ['vertical', 'off']];
const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));

function finishedRun() {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  return JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'ext-job')
    .replaceAll('<uuid:2>', 'ext-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
}

/** Новый клип сервера: копия соседа с другим ключом, моментом, именем и файлом. */
function freshClip(base, n) {
  const clip = structuredClone(base);
  clip.uid = `uid-c${n}`;
  clip.title = `Клип c${n}`;
  clip.clip = `clip_00${n}.mp4`;
  clip.candidate_id = `cand-c${n}`;
  clip.url = `/files/ext-job/clip_00${n}.mp4`;
  clip.vertical_url = null;
  return clip;
}

// DUMP_EXT=1 записывает факты вместо сверки — так сняты ожидания ниже.
const recorded = {};
const check = (name, actual) => {
  if (process.env.DUMP_EXT) recorded[name] = actual;
  else assert.deepEqual(actual, EXPECTED[name], name);
};

// Что видит человек, одним снимком: колода, окно клипа и сообщения внизу.
const view = page => page.evaluate(() => {
  const deck = document.querySelector('#clipDeck');
  const dialog = document.querySelector('#clipStage');
  const card = dialog?.open ? dialog.querySelector('.clip:not([hidden])') : null;
  return {
    tiles: [...deck.children].map(node => node.classList.contains('cliptile') ? [
      node.dataset.clipKey, node.dataset.serverKey ?? null, node.dataset.rank ?? null,
      [...node.classList].filter(c => c !== 'cliptile' && c !== 'is-flashed' && c !== 'is-open').sort().join(' '),
      node.querySelector('.cliptile__name')?.textContent ?? null,
      [...node.querySelectorAll('.cliptile__mark')].map(m => m.textContent).join('|'),
      [...node.querySelectorAll('.cliptile__act')].map(b => b.disabled ? 'off' : 'on').join(','),
    ] : [[...node.classList].sort().join(' '), node.textContent]),
    stage: dialog?.open ? {
      card: card?.dataset.serverKey ?? null,
      del: document.querySelector('#clipStageDelete')?.disabled ?? null,
      replace: document.querySelector('#clipStageReplace')?.disabled ?? null,
    } : null,
    // Сообщения без «Отменить» уходят сами через 6 с — берутся все, что были.
    toasts: window.__toasts.splice(0),
  };
});

const EXPECTED_STAGE_BUTTONS = {
  idle: { remove: { hidden: false, disabled: false }, replace: { hidden: false, disabled: false } },
  replacing: { remove: { hidden: false, disabled: true }, replace: { hidden: false, disabled: true } },
  replaced: { remove: { hidden: false, disabled: false }, replace: { hidden: false, disabled: false } },
};
const stageButtonRecord = {};
const checkStageButtons = async (page, name) => {
  const actual = await page.evaluate(() => {
    const remove = document.querySelector('#clipStageDelete');
    const replace = document.querySelector('#clipStageReplace');
    return {
      remove: { hidden: remove.hidden, disabled: remove.disabled },
      replace: { hidden: replace.hidden, disabled: replace.disabled },
    };
  });
  if (process.env.DUMP_STAGE_BUTTONS) stageButtonRecord[name] = actual;
  else assert.deepEqual(actual, EXPECTED_STAGE_BUTTONS[name], `stage buttons: ${name}`);
};

// Каждое появившееся сообщение внизу экрана, по порядку и по разу: контейнер
// переезжает между окном клипа и страницей, и его узлы приходят снова.
const watchToasts = () => {
  window.__toasts = [];
  const known = new WeakSet();
  new MutationObserver(records => {
    for (const record of records) for (const node of record.addedNodes) {
      if (node.nodeType !== 1) continue;
      const toasts = node.matches('.cliptoast') ? [node] : [...node.querySelectorAll('.cliptoast')];
      for (const toast of toasts) {
        if (known.has(toast)) continue;
        known.add(toast);
        window.__toasts.push((toast.classList.contains('cliptoast--error') ? 'error: ' : '') + toast.textContent);
      }
    }
  }).observe(document, { childList: true, subtree: true });
};

test('clip extension: replace from the window follows the new clip, add reports done and failed, polling stops', { timeout: 120_000 }, async t => {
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
    await page.addInitScript(watchToasts);
    const reply = finishedRun();
    const [c1, c2, c3] = reply.clips;
    const c4 = freshClip(c2, 4);
    const c5 = freshClip(c3, 5);
    const replaceAccepted = JSON.parse(JSON.stringify(fixture('POST /api/jobs/{job_id}/clips/{key}/replace', 'ok').response)
      .replaceAll('<uuid:2>', 'ext-r').replaceAll('<op-id:1>', 'r1').replaceAll('uid-c1', 'uid-c2'));
    const addAccepted = JSON.parse(JSON.stringify(fixture('POST /api/jobs/{job_id}/clips', 'ok').response)
      .replaceAll('<uuid:2>', 'ext-a').replaceAll('<op-id:1>', 'a1').replaceAll('<op-id:2>', 'a2'));
    const r1 = replaceAccepted.body.ops[0];
    const [a1, a2] = addAccepted.body.ops;
    let phase = 'idle';
    const snapshots = {
      idle: () => reply,
      replacing: () => ({ ...reply, extension: { id: 'ext-r', status: 'running', ops: [{ ...r1, state: 'working' }] } }),
      replaced: () => ({ ...reply, clips: [c1, c4, c3],
        extension: { id: 'ext-r', status: 'done', ops: [{ ...r1, state: 'done', result_uid: 'uid-c4' }] } }),
      adding: () => ({ ...reply, clips: [c1, c4, c3],
        extension: { id: 'ext-a', status: 'running', ops: [{ ...a1, state: 'working' }, { ...a2, state: 'pending' }] } }),
      added: () => ({ ...reply, clips: [c1, c4, c3, c5],
        extension: { id: 'ext-a', status: 'done', ops: [
          { ...a1, state: 'failed', error: 'Свободных моментов не осталось' },
          { ...a2, state: 'done', result_uid: 'uid-c5' },
        ] } }),
    };
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'ext-job' } },
      'GET /api/jobs/ext-job': () => ({ status: 200, body: snapshots[phase]() }),
      'POST /api/jobs/ext-job/clips/uid-c2/replace': () => { phase = 'replacing'; return replaceAccepted; },
      'POST /api/jobs/ext-job/clips': () => { phase = 'adding'; return addAccepted; },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '100%'
      && document.querySelectorAll('#clipDeck .cliptile').length === 3, null, { timeout: 15_000 });
    const polls = () => state.seen.filter(r => r.method === 'GET' && r.path === '/api/jobs/ext-job').length;

    // Замена из окна: пометка «Заменяю…» и выключенные кнопки — у плитки и в окне.
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c2"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    await checkStageButtons(page, 'idle');
    await page.locator('#clipStageReplace').click();
    await page.waitForFunction(() => document.querySelector('#clipDeck .cliptile--replacing[data-server-key="uid-c2"]')
      && document.querySelector('#clipStageReplace')?.disabled, null, { timeout: 10_000 });
    check('replacing', await view(page));
    await checkStageButtons(page, 'replacing');

    // Замена готова: окно переходит на новый клип, а не закрывается.
    phase = 'replaced';
    await page.waitForFunction(() => document.querySelector('#clipDeck .cliptile[data-server-key="uid-c4"]')
      && document.querySelector('#clipStage .clip:not([hidden])')?.dataset.serverKey === 'uid-c4', null, { timeout: 10_000 });
    check('replaced', await view(page));
    await checkStageButtons(page, 'replaced');

    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);

    // Дорезка двух: заготовки в конце, потом одна не получилась, другая готова.
    await page.locator('#clipAddBtn').click();
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile--pending').length === 2
      && document.querySelector('#clipDeck .cliptile--pending.is-working'), null, { timeout: 10_000 });
    check('adding', await view(page));
    phase = 'added';
    await page.waitForFunction(() => document.querySelector('#clipDeck .cliptile[data-server-key="uid-c5"]')
      && !document.querySelector('#clipDeck .cliptile--pending')
      && window.__toasts.some(text => text.startsWith('error: ')), null, { timeout: 10_000 });
    check('added', await view(page));

    // Несделанных операций нет — опрос остановился.
    const settled = polls();
    await page.waitForTimeout(4_500);
    assert.equal(polls(), settled, 'после конца дорезки страница больше не опрашивает прогон');

    if (process.env.DUMP_EXT) console.log('RECORDED ' + JSON.stringify(recorded) + ' ERRORS ' + JSON.stringify(state.errors));
    assert.equal(state.seen.filter(r => r.method === 'POST' && r.path.endsWith('/replace')).length, 1);
    assert.equal(state.seen.filter(r => r.method === 'POST' && r.path === '/api/jobs/ext-job/clips').length, 1);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
    if (process.env.DUMP_STAGE_BUTTONS) fs.writeFileSync(process.env.DUMP_STAGE_BUTTONS,
      JSON.stringify(stageButtonRecord, null, 2) + '\n');
  } finally {
    await closeBrowserSite(browser, site);
  }
});

// Записано на старом коде (legacy.js держит дорезку и опрос), этап 5, порция 5.5г,
// на 5c3fff1; три записи подряд совпали.
const EXPECTED = {
 "replacing": {
  "tiles": [
   [
    "k3ho3d",
    "uid-c1",
    "1",
    "cliptile--top",
    "Клип c1",
    "",
    "on,on"
   ],
   [
    "k3ho3e",
    "uid-c2",
    "2",
    "cliptile--replacing",
    "Клип c2",
    "Заменяю…",
    "off,off"
   ],
   [
    "k3ho3f",
    "uid-c3",
    "3",
    "",
    "Клип c3",
    "",
    "on,on"
   ]
  ],
  "stage": {
   "card": "uid-c2",
   "del": true,
   "replace": true
  },
  "toasts": [
   "Режу замену — старый клип останется, пока новый не готов"
  ]
 },
 "replaced": {
  "tiles": [
   [
    "k3ho3d",
    "uid-c1",
    "1",
    "cliptile--top",
    "Клип c1",
    "",
    "on,on"
   ],
   [
    "k1dls6v3",
    "uid-c4",
    "2",
    "",
    "Клип c4",
    "",
    "on,on"
   ],
   [
    "k3ho3f",
    "uid-c3",
    "3",
    "",
    "Клип c3",
    "",
    "on,on"
   ]
  ],
  "stage": {
   "card": "uid-c4",
   "del": false,
   "replace": false
  },
  "toasts": [
   "Клип заменён"
  ]
 },
 "adding": {
  "tiles": [
   [
    "k3ho3d",
    "uid-c1",
    "1",
    "cliptile--top",
    "Клип c1",
    "",
    "on,on"
   ],
   [
    "k1dls6v3",
    "uid-c4",
    "2",
    "",
    "Клип c4",
    "",
    "on,on"
   ],
   [
    "k3ho3f",
    "uid-c3",
    "3",
    "",
    "Клип c3",
    "",
    "on,on"
   ],
   [
    "op-a1",
    null,
    null,
    "cliptile--pending is-working",
    "Режу клип…",
    "",
    ""
   ],
   [
    "op-a2",
    null,
    null,
    "cliptile--pending",
    "Ждёт очереди…",
    "",
    ""
   ]
  ],
  "stage": null,
  "toasts": [
   "Режу — новые клипы появятся в конце колоды"
  ]
 },
 "added": {
  "tiles": [
   [
    "k3ho3d",
    "uid-c1",
    "1",
    "cliptile--top",
    "Клип c1",
    "",
    "on,on"
   ],
   [
    "k1dls6v3",
    "uid-c4",
    "2",
    "",
    "Клип c4",
    "",
    "on,on"
   ],
   [
    "k3ho3f",
    "uid-c3",
    "3",
    "",
    "Клип c3",
    "",
    "on,on"
   ],
   [
    "k1dls6v4",
    "uid-c5",
    "4",
    "",
    "Клип c5",
    "",
    "on,on"
   ]
  ],
  "stage": null,
  "toasts": [
   "error: Новый клип не получился. Свободных моментов не осталось",
   "Новый клип готов"
  ]
 }
}
