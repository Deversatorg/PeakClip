// Этап 5, порция 5.5д: оценка клипа 0–3 в окне клипа (режим разработчика, клип
// без голоса сервиса). Сценарий записан на старом коде (legacy.js слушает change
// и правит узлы оценки руками) до переноса в React.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const LOOKS = [['resolution', '720p'], ['vertical', 'off']];
const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));

/** Готовый прогон, где у клипов нет голоса сервиса: тогда карточка спрашивает оценку 0–3. */
function finishedRun() {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'rate-job')
    .replaceAll('<uuid:2>', 'rate-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  for (const clip of reply.clips) delete clip.rating;
  return reply;
}

// DUMP_RATE=1 записывает факты вместо сверки — так сняты ожидания ниже.
const recorded = {};
const check = (name, actual) => {
  if (process.env.DUMP_RATE) recorded[name] = actual;
  else assert.deepEqual(actual, EXPECTED[name], name);
};

// Блок оценки открытого клипа: что выбрано, что выключено, что сказано.
const rating = page => page.evaluate(() => {
  const card = document.querySelector('#clipStage .clip:not([hidden])');
  const box = card?.querySelector('.clip__rating');
  if (!box) return null;
  const status = box.querySelector('.clip__rating-status');
  return {
    candidate: box.dataset.candidate,
    version: box.dataset.version,
    visible: box.getBoundingClientRect().height > 0,
    question: box.querySelector('.clip__rating-label')?.textContent ?? null,
    grades: [...box.querySelectorAll('label.clip__grade')].map(label => {
      const input = label.querySelector('input');
      return [input.value, label.textContent, input.checked ? 'checked' : '', input.disabled ? 'off' : 'on'];
    }),
    hint: box.querySelector('.clip__rating-hint')?.textContent ?? null,
    status: status?.textContent ?? null,
    title: status?.title ?? null,
    touched: card.dataset.touched ?? null,
  };
});

const grade = (page, value) => page.locator('#clipStage .clip:not([hidden]) .clip__rating label.clip__grade')
  .filter({ has: page.locator(`input[value="${value}"]`) }).click();

test('clip rating: saving shows progress, a saved grade stays, a refused one returns to the saved grade, invalid sends its tag', { timeout: 120_000 }, async t => {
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
    const [c1] = reply.clips;
    const ratingPath = `/api/runs/rate-run/candidates/${c1.candidate_id}/versions/${c1.clip_version.version_id}/ratings`;
    const bodies = [];
    let release = null;
    const answers = [];
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'rate-job' } },
      'GET /api/jobs/rate-job': { status: 200, body: reply },
      [`POST ${ratingPath}`]: async request => {
        bodies.push(JSON.parse(request.postData()));
        await new Promise(resolve => { release = resolve; });
        return answers.shift();
      },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '100%'
      && document.querySelectorAll('#clipDeck .cliptile').length === 3, null, { timeout: 15_000 });
    // Режим разработчика: оценка — служебный блок (.dev-only), без него она спрятана.
    await page.evaluate(() => document.body.classList.add('is-dev'));
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__rating'));
    check('fresh', await rating(page));

    const waitRelease = async () => {
      const deadline = Date.now() + 10_000;
      while (!release) {
        if (Date.now() > deadline) throw new Error('rating request did not arrive');
        await new Promise(resolve => setTimeout(resolve, 20));
      }
    };
    const answer = reply => {
      answers.push(reply);
      const go = release; release = null; go();
    };

    // Оценка уходит: группа выключена, пока сервер не ответил.
    await grade(page, '2');
    await waitRelease();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__rating-status')?.textContent);
    check('saving', await rating(page));
    await answer({ status: 200, body: { rating: { relevance: 2 } } });
    await page.waitForFunction(() => !document.querySelector('#clipStage .clip:not([hidden]) .clip__rating input').disabled
      && document.querySelector('#clipStage .clip:not([hidden]) .clip__rating-status').textContent !== 'Сохраняю…');
    check('saved', await rating(page));

    // Сервер отказал: выбор снят, причина — в подсказке, а не в тексте.
    await grade(page, '3');
    await waitRelease();
    await answer({ status: 409, body: { detail: 'Версия устарела' } });
    await page.waitForFunction(() => !document.querySelector('#clipStage .clip:not([hidden]) .clip__rating input').disabled
      && document.querySelector('#clipStage .clip:not([hidden]) .clip__rating-status').textContent !== 'Сохраняю…');
    check('refused', await rating(page));

    // Invalid — не ступень шкалы, а пометка сломанного файла.
    await grade(page, 'invalid');
    await waitRelease();
    await answer({ status: 200, body: { rating: { relevance: null } } });
    await page.waitForFunction(() => !document.querySelector('#clipStage .clip:not([hidden]) .clip__rating input').disabled
      && document.querySelector('#clipStage .clip:not([hidden]) .clip__rating-status').textContent !== 'Сохраняю…');
    check('invalid', await rating(page));
    check('bodies', bodies);

    if (process.env.DUMP_RATE) console.log('RECORDED ' + JSON.stringify(recorded) + ' ERRORS ' + JSON.stringify(state.errors));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('clip rating: a moment in both tops shares one grade between its two cards', { timeout: 120_000 }, async t => {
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
    reply.ranking_groups = { mode: 'chat_ml_union' };
    const ranks = { c1: [1, 2], c2: [2, null], c3: [null, 1] };
    reply.clips.forEach(clip => Object.assign(clip, {
      ranking_mode: 'chat_ml_union', chat_rank: ranks[clip.candidate_id][0], ml_rank: ranks[clip.candidate_id][1],
    }));
    const [c1] = reply.clips;
    const ratingPath = `/api/runs/rate-run/candidates/${c1.candidate_id}/versions/${c1.clip_version.version_id}/ratings`;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'rate-job' } },
      'GET /api/jobs/rate-job': { status: 200, body: reply },
      [`POST ${ratingPath}`]: { status: 200, body: { rating: { relevance: 3 } } },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length === 4, null, { timeout: 15_000 });
    await page.evaluate(() => document.body.classList.add('is-dev'));
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__rating'));
    await grade(page, '3');
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__rating-status')
      ?.textContent.startsWith('Сохранено'), null, { timeout: 10_000 });

    // Обе карточки момента: та, где оценили, и её двойник из другого топа.
    const twins = await page.locator('#clipsList .clip[data-server-key="uid-c1"]').evaluateAll(cards => cards.map(card => ({
      key: card.dataset.clipKey.replace(/-[^-]+$/, ''),
      checked: [...card.querySelectorAll('.clip__rating input')].filter(input => input.checked).map(input => input.value),
      status: card.querySelector('.clip__rating-status')?.textContent ?? null,
      touched: card.dataset.touched ?? null,
    })));
    check('twins', twins);
    assert.equal(state.seen.filter(r => r.method === 'POST' && r.path === ratingPath).length, 1);

    if (process.env.DUMP_RATE) console.log('RECORDED ' + JSON.stringify(recorded) + ' ERRORS ' + JSON.stringify(state.errors));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

// Записано на старом коде (legacy.js слушает change и правит узлы оценки руками),
// этап 5, порция 5.5д, на 375e032; три записи подряд совпали. Два отличия
// намеренные (перенос в React), в старой записи было иначе:
// - refused: после отказа на кнопках снова то, что сохранено на сервере («2»),
//   а не пусто — старый код снимал и уже сохранённую оценку;
// - invalid: у сообщения об успехе нет подсказки — старый код оставлял на нём
//   причину прошлого отказа («Версия устарела»).
const EXPECTED = {
 "fresh": {
  "candidate": "c1",
  "version": "81187a9e338ba7deeed46654",
  "visible": true,
  "question": "Насколько хорош этот момент?",
  "grades": [
   [
    "0",
    "0 · Мимо",
    "",
    "on"
   ],
   [
    "1",
    "1 · Слабый",
    "",
    "on"
   ],
   [
    "2",
    "2 · Хороший",
    "",
    "on"
   ],
   [
    "3",
    "3 · Очень сильный",
    "",
    "on"
   ],
   [
    "invalid",
    "Invalid · видео / звук сломаны",
    "",
    "on"
   ]
  ],
  "hint": "0 — нечего публиковать; 1 — интересное есть, но слабо; 2 — оставил бы; 3 — один из лучших моментов. Invalid — не «не уверен», а сломанный файл. Необязательно: на этот прогон оценка не влияет, она учит ранжирование.",
  "status": "",
  "title": "",
  "touched": null
 },
 "saving": {
  "candidate": "c1",
  "version": "81187a9e338ba7deeed46654",
  "visible": true,
  "question": "Насколько хорош этот момент?",
  "grades": [
   [
    "0",
    "0 · Мимо",
    "",
    "off"
   ],
   [
    "1",
    "1 · Слабый",
    "",
    "off"
   ],
   [
    "2",
    "2 · Хороший",
    "checked",
    "off"
   ],
   [
    "3",
    "3 · Очень сильный",
    "",
    "off"
   ],
   [
    "invalid",
    "Invalid · видео / звук сломаны",
    "",
    "off"
   ]
  ],
  "hint": "0 — нечего публиковать; 1 — интересное есть, но слабо; 2 — оставил бы; 3 — один из лучших моментов. Invalid — не «не уверен», а сломанный файл. Необязательно: на этот прогон оценка не влияет, она учит ранжирование.",
  "status": "Сохраняю…",
  "title": "",
  "touched": null
 },
 "saved": {
  "candidate": "c1",
  "version": "81187a9e338ba7deeed46654",
  "visible": true,
  "question": "Насколько хорош этот момент?",
  "grades": [
   [
    "0",
    "0 · Мимо",
    "",
    "on"
   ],
   [
    "1",
    "1 · Слабый",
    "",
    "on"
   ],
   [
    "2",
    "2 · Хороший",
    "checked",
    "on"
   ],
   [
    "3",
    "3 · Очень сильный",
    "",
    "on"
   ],
   [
    "invalid",
    "Invalid · видео / звук сломаны",
    "",
    "on"
   ]
  ],
  "hint": "0 — нечего публиковать; 1 — интересное есть, но слабо; 2 — оставил бы; 3 — один из лучших моментов. Invalid — не «не уверен», а сломанный файл. Необязательно: на этот прогон оценка не влияет, она учит ранжирование.",
  "status": "Сохранено: 2 · Хороший",
  "title": "",
  "touched": "1"
 },
 "refused": {
  "candidate": "c1",
  "version": "81187a9e338ba7deeed46654",
  "visible": true,
  "question": "Насколько хорош этот момент?",
  "grades": [
   [
    "0",
    "0 · Мимо",
    "",
    "on"
   ],
   [
    "1",
    "1 · Слабый",
    "",
    "on"
   ],
   [
    "2",
    "2 · Хороший",
    "checked",
    "on"
   ],
   [
    "3",
    "3 · Очень сильный",
    "",
    "on"
   ],
   [
    "invalid",
    "Invalid · видео / звук сломаны",
    "",
    "on"
   ]
  ],
  "hint": "0 — нечего публиковать; 1 — интересное есть, но слабо; 2 — оставил бы; 3 — один из лучших моментов. Invalid — не «не уверен», а сломанный файл. Необязательно: на этот прогон оценка не влияет, она учит ранжирование.",
  "status": "Оценка не сохранена: попробуйте ещё раз.",
  "title": "Версия устарела",
  "touched": "1"
 },
 "invalid": {
  "candidate": "c1",
  "version": "81187a9e338ba7deeed46654",
  "visible": true,
  "question": "Насколько хорош этот момент?",
  "grades": [
   [
    "0",
    "0 · Мимо",
    "",
    "on"
   ],
   [
    "1",
    "1 · Слабый",
    "",
    "on"
   ],
   [
    "2",
    "2 · Хороший",
    "",
    "on"
   ],
   [
    "3",
    "3 · Очень сильный",
    "",
    "on"
   ],
   [
    "invalid",
    "Invalid · видео / звук сломаны",
    "checked",
    "on"
   ]
  ],
  "hint": "0 — нечего публиковать; 1 — интересное есть, но слабо; 2 — оставил бы; 3 — один из лучших моментов. Invalid — не «не уверен», а сломанный файл. Необязательно: на этот прогон оценка не влияет, она учит ранжирование.",
  "status": "Сохранено: Invalid · видео / звук сломаны",
  "title": "",
  "touched": "1"
 },
 "twins": [
  {"key": "chat", "checked": ["3"], "status": "Сохранено: 3 · Очень сильный", "touched": "1"},
  {"key": "ml", "checked": ["3"], "status": "Сохранено: 3 · Очень сильный", "touched": "1"}
 ],
 "bodies": [
  {
   "relevance": 2,
   "review_status": "graded",
   "issue_tags": [],
   "note": ""
  },
  {
   "relevance": 3,
   "review_status": "graded",
   "issue_tags": [],
   "note": ""
  },
  {
   "relevance": null,
   "review_status": "invalid",
   "issue_tags": [
    "technical_error"
   ],
   "note": ""
  }
 ]
};
