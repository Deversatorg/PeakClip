// Этап 5, порция 5.6.2: вшивание названия в видео и пакет. Сценарий записан на
// старом коде (legacy.js держит burnSingleCard, часы вшивания, тексты отказов
// и подтверждение кнопки «Вшить во все клипы») до выноса в модули и React.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const LOOKS = [['resolution', '720p'], ['vertical', 'off']];
const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));
const ORIGINAL = [{ id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true }];
const PAYLOAD_STYLE_META = {
  profiles: { tiktok_classic: { colour: '#FFFFFF', size: 1, outline: 4, shadow: 2, plate: false,
    plate_colour: '#000000', plate_alpha: 0.55, plate_radius: 16, position: 'center', duration: 2.5, mode: 'intro' } },
  bounds: {}, base_size: { tiktok_classic: 108 },
  color_grade: { defaults: { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }, bounds: {} },
};

function finishedRun(jobId) {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', jobId)
    .replaceAll('<uuid:2>', `${jobId}-run`).replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  reply.clips = reply.clips.map(clip => ({ ...clip, versions: ORIGINAL, active_version: 'v1' }));
  return reply;
}

const burnedReply = body => ({ status: 200, body: { version_id: 'v2', active_version: 'v2',
  versions: [{ ...ORIGINAL[0], active: false }, { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: true }],
  url: String(body.clip_url).replace(/\.mp4$/, '-burned.mp4'), title: body.new_title } });

// DUMP_BURN=1 записывает факты вместо сверки — так сняты ожидания ниже.
const recorded = {};
const check = (name, actual) => {
  if (process.env.DUMP_BURN) recorded[name] = actual;
  else assert.deepEqual(actual, EXPECTED[name], name);
};

// Строка статуса открытого клипа: текст без хода часов, вид, подсказка, озвучка.
const status = page => page.evaluate(() => {
  const el = document.querySelector('#clipStage .clip:not([hidden]) .clip__title-status');
  return el && {
    text: el.textContent.replace(/\d+:\d\d$/, 'm:ss'),
    className: el.className,
    title: el.getAttribute('title'),
    live: el.getAttribute('aria-live'),
    input: document.querySelector('#clipStage .clip:not([hidden]) .clip__title-input')?.disabled ?? null,
  };
});

// Кнопка «Вшить во все клипы» в шапке колоды и её «Отмена».
const batch = page => page.evaluate(() => {
  const btn = document.querySelector('#burnAllTitlesBtn');
  const cancel = document.querySelector('.btn--burn-all-cancel');
  return {
    text: btn.textContent.trim(),
    classes: [...btn.classList].sort().join(' '),
    disabled: btn.disabled,
    cancel: cancel ? cancel.textContent : null,
  };
});

async function open(t, jobId, reply, handlers) {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') throw new Error('Playwright is required');
    t.skip('Playwright не установлен'); return null;
  }
  const site = await startSite();
  const browser = await playwright.chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
  const state = await mockHome(page, site.base, {
    'POST /api/jobs': { status: 202, body: { job_id: jobId } },
    [`GET /api/jobs/${jobId}`]: { status: 200, body: reply },
    ...handlers,
  });
  await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
  await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
  await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '100%'
    && document.querySelectorAll('#clipDeck .cliptile').length === 3, null, { timeout: 15_000 });
  return { page, state, close: async () => { await closeBrowserSite(browser, site); } };
}

test('title burn sends the complete editor payload', { timeout: 90_000 }, async t => {
  let payload = null;
  const reply = finishedRun('burn-payload-job');
  const opened = await open(t, 'burn-payload-job', reply, {
    'GET /api/title-style': { status: 200, body: PAYLOAD_STYLE_META },
    'POST /api/clips/rerender-title': request => {
      payload = request.postDataJSON();
      return burnedReply(payload);
    },
  });
  if (!opened) return;
  const { page, state, close } = opened;
  try {
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="title"]').click();
    await card.locator('[data-knob="size"]').fill('1.4');
    await card.locator('.clip__tab[data-tab="color"]').click();
    await card.locator('[data-grade="brightness"]').fill('0.2');
    const field = card.locator('.clip__title-input');
    await field.fill('Название для файла');
    await field.press('Control+Enter');
    await page.waitForFunction(() => /is-success/.test(document.querySelector('#clipStage .clip:not([hidden]) .clip__title-status')?.className),
      null, { timeout: 15_000 });
    assert.ok(payload);
    assert.deepEqual(Object.keys(payload), ['clip_url', 'vertical_url', 'subtitle_url', 'new_title',
      'subtitle_style', 'title_style', 'color_grade', 'music', 'footage', 'title_profile']);
    assert.equal(payload.new_title, 'Название для файла');
    assert.equal(payload.title_style.size, 1.4);
    assert.equal(payload.color_grade.brightness, 0.2);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
    if (process.env.DUMP_BURN_PAYLOAD) fs.writeFileSync(process.env.DUMP_BURN_PAYLOAD,
      JSON.stringify(payload, null, 2) + '\n');
  } finally {
    await close();
  }
});

test('title burn: the clock while it runs, the outcome, and each refusal in words', { timeout: 150_000 }, async t => {
  // Ответы прожига по очереди; null — оборвать соединение.
  const answers = [];
  let release = null;
  const reply = finishedRun('burn-one-job');
  const opened = await open(t, 'burn-one-job', reply, {
    'POST /api/clips/rerender-title': async request => {
      const next = answers.shift();
      if (next === 'hold') await new Promise(resolve => { release = resolve; });
      if (next === 'hold' || next === 'ok') return burnedReply(request.postDataJSON());
      if (next === null) return { abort: 'failed' };
      return next;
    },
  });
  if (!opened) return;
  const { page, state, close } = opened;
  try {
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const field = page.locator('#clipStage .clip:not([hidden]) .clip__title-input');
    const burn = async () => { await field.press('Control+Enter'); };
    const settled = () => page.waitForFunction(() => {
      const el = document.querySelector('#clipStage .clip:not([hidden]) .clip__title-status');
      return el && /is-(success|error)/.test(el.className)
        && !document.querySelector('#clipStage .clip:not([hidden]) .clip__title-input').disabled;
    }, null, { timeout: 15_000 });

    // Пустое название не уходит на сервер.
    await field.fill('   ');
    await burn();
    await page.waitForFunction(() => /is-error/.test(document.querySelector('#clipStage .clip:not([hidden]) .clip__title-status')?.className));
    check('empty', await status(page));

    // Пока сервер думает: часы, поле выключено, строка молчит для читалки.
    await field.fill('Новое название');
    answers.push('hold');
    await burn();
    await page.waitForFunction(() => /Вшиваю/.test(document.querySelector('#clipStage .clip:not([hidden]) .clip__title-status')?.textContent));
    check('burning', await status(page));
    for (let i = 0; !release && i < 500; i++) await new Promise(resolve => setTimeout(resolve, 20));
    release();
    await settled();
    check('burned', await status(page));

    // Отказы — каждый своими словами; исходная причина остаётся в подсказке.
    const refusals = [
      ['storage', { status: 402, body: { detail: 'quota' } }],
      ['rate', { status: 429, body: { detail: 'slow down' } }],
      ['paused', { status: 503, body: { detail: 'pilot_paused' } }],
      ['disk', { status: 503, body: { detail: 'disk_space_low' } }],
      ['gone', { status: 404, body: { detail: 'clip not found' } }],
      ['encode', { status: 500, body: { detail: 'ffmpeg failed' } }],
      ['bad', { status: 400, body: { detail: 'Название слишком длинное' } }],
      ['network', null],
    ];
    for (const [name, answer] of refusals) {
      await field.fill('Название ' + name);
      answers.push(answer);
      await burn();
      await settled();
      check('refused ' + name, await status(page));
    }
    if (process.env.DUMP_BURN) console.log('RECORDED ' + JSON.stringify(recorded) + ' ERRORS ' + JSON.stringify(state.errors));
    assert.equal(state.seen.filter(r => r.method === 'POST' && r.path === '/api/clips/rerender-title').length, 1 + refusals.length);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await close();
  }
});

test('burn all from the deck head: arm, cancel, confirm, progress and a partial result', { timeout: 150_000 }, async t => {
  const reply = finishedRun('burn-all-job');
  const burned = [];
  let hold = null;
  const opened = await open(t, 'burn-all-job', reply, {
    'POST /api/clips/rerender-title': async request => {
      const body = request.postDataJSON();
      burned.push(body.new_title);
      if (burned.length === 1) await new Promise(resolve => { hold = resolve; });
      // Второй клип сервер не вшивает.
      if (body.new_title === 'Второй') return { status: 500, body: { detail: 'ffmpeg failed' } };
      return burnedReply(body);
    },
  });
  if (!opened) return;
  const { page, state, close } = opened;
  try {
    // Ничего не правили — вшивать нечего.
    check('idle', await batch(page));
    await page.locator('#burnAllTitlesBtn').click();
    await page.locator('#burnAllTitlesBtn').click();
    check('nothing to burn', await batch(page));
    await page.waitForFunction(() => /Вшить во все клипы/.test(document.querySelector('#burnAllTitlesBtn').textContent), null, { timeout: 6000 });
    check('back from nothing', await batch(page));

    // Правим два клипа: в окне меняем названия.
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    for (const [title, next] of [['Первый', true], ['Второй', false]]) {
      const key = await page.locator('#clipStage .clip:not([hidden])').getAttribute('data-clip-key');
      await page.locator('#clipStage .clip:not([hidden]) .clip__title-input').fill(title);
      await page.waitForFunction(k => document.querySelector(`#clipsList .clip[data-clip-key="${k}"] .clip__download`)
        ?.classList.contains('is-burn'), key);
      if (next) {
        await page.locator('#clipStageNext').click();
        await page.waitForFunction(k => document.querySelector('#clipStage .clip:not([hidden])')?.dataset.clipKey !== k, key);
      }
    }
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);

    // Первый щелчок взводит, «Отмена» снимает.
    await page.locator('#burnAllTitlesBtn').click();
    check('armed', await batch(page));
    await page.locator('.btn--burn-all-cancel').click();
    check('cancelled', await batch(page));

    // Взвести и подтвердить: идёт пакет, кнопка выключена и считает.
    await page.locator('#burnAllTitlesBtn').click();
    await page.locator('#burnAllTitlesBtn').click();
    await page.waitForFunction(() => document.querySelector('#burnAllTitlesBtn').disabled);
    check('running', await batch(page));
    for (let i = 0; !hold && i < 500; i++) await new Promise(resolve => setTimeout(resolve, 20));
    hold();
    await page.waitForFunction(() => !document.querySelector('#burnAllTitlesBtn').disabled, null, { timeout: 15_000 });
    check('partial', await batch(page));
    assert.deepEqual(burned, ['Первый', 'Второй']);
    await page.waitForFunction(() => /Вшить во все клипы/.test(document.querySelector('#burnAllTitlesBtn').textContent), null, { timeout: 7000 });
    check('back from partial', await batch(page));

    if (process.env.DUMP_BURN) console.log('RECORDED ' + JSON.stringify(recorded) + ' ERRORS ' + JSON.stringify(state.errors));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await close();
  }
});

// Записано на старом коде (legacy.js держит прожиг, часы, тексты отказов и
// подтверждение кнопки), этап 5, порция 5.6.2, на 5fc8b78; три записи подряд
// совпали. Намеренных отличий нет.
const EXPECTED = {
 "empty": {
  "text": "Название не может быть пустым",
  "className": "clip__title-status is-error",
  "title": null,
  "live": "polite",
  "input": false
 },
 "burning": {
  "text": "Вшиваю… m:ss",
  "className": "clip__title-status",
  "title": null,
  "live": "off",
  "input": true
 },
 "burned": {
  "text": "✓ Вшито в видео",
  "className": "clip__title-status is-success",
  "title": null,
  "live": "polite",
  "input": false
 },
 "refused storage": {
  "text": "Ошибка вшивания: Лимит хранения готовых клипов исчерпан. Удалите старые нарезки или дождитесь их очистки.",
  "className": "clip__title-status is-error",
  "title": "quota",
  "live": "polite",
  "input": false
 },
 "refused rate": {
  "text": "Ошибка вшивания: Слишком часто — попробуйте через несколько минут.",
  "className": "clip__title-status is-error",
  "title": "slow down",
  "live": "polite",
  "input": false
 },
 "refused paused": {
  "text": "Ошибка вшивания: Новые задачи временно приостановлены. Готовые клипы и история доступны.",
  "className": "clip__title-status is-error",
  "title": "pilot_paused",
  "live": "polite",
  "input": false
 },
 "refused disk": {
  "text": "Ошибка вшивания: На сервере мало свободного места. Новые задачи временно недоступны. Повторите позже.",
  "className": "clip__title-status is-error",
  "title": "disk_space_low",
  "live": "polite",
  "input": false
 },
 "refused gone": {
  "text": "Ошибка вшивания: файл клипа не найден — похоже, папку прогона уже очистили. Запустите нарезку заново.",
  "className": "clip__title-status is-error",
  "title": "clip not found",
  "live": "polite",
  "input": false
 },
 "refused encode": {
  "text": "Ошибка вшивания: сервер не смог перекодировать видео. Подробности — в журнале сервера.",
  "className": "clip__title-status is-error",
  "title": "ffmpeg failed",
  "live": "polite",
  "input": false
 },
 "refused bad": {
  "text": "Ошибка вшивания: Название слишком длинное",
  "className": "clip__title-status is-error",
  "title": "Название слишком длинное",
  "live": "polite",
  "input": false
 },
 "refused network": {
  "text": "Ошибка вшивания: не удалось связаться с сервером — проверьте, что он запущен.",
  "className": "clip__title-status is-error",
  "title": "Failed to fetch",
  "live": "polite",
  "input": false
 },
 "idle": {
  "text": "Вшить во все клипы",
  "classes": "btn btn--burn-all",
  "disabled": false,
  "cancel": null
 },
 "nothing to burn": {
  "text": "Во всех клипах всё вшито",
  "classes": "btn btn--burn-all",
  "disabled": false,
  "cancel": null
 },
 "back from nothing": {
  "text": "Вшить во все клипы",
  "classes": "btn btn--burn-all",
  "disabled": false,
  "cancel": null
 },
 "armed": {
  "text": "Точно вшить во все видео?",
  "classes": "btn btn--burn-all is-armed",
  "disabled": false,
  "cancel": "Отмена"
 },
 "cancelled": {
  "text": "Вшить во все клипы",
  "classes": "btn btn--burn-all",
  "disabled": false,
  "cancel": null
 },
 "running": {
  "text": "Вшиваю (1/2)…",
  "classes": "btn btn--burn-all is-burning",
  "disabled": true,
  "cancel": null
 },
 "partial": {
  "text": "Вшито 1 из 2 (1 с ошибкой)",
  "classes": "btn btn--burn-all",
  "disabled": false,
  "cancel": null
 },
 "back from partial": {
  "text": "Вшить во все клипы",
  "classes": "btn btn--burn-all",
  "disabled": false,
  "cancel": null
 }
};
