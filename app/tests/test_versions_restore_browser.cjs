// Этап 5, порция 5.6.3: переключение версий клипа и «Вернуть исходное видео».
// Сценарий записан на старом коде (legacy.js держит switchCardVersion,
// handleRestoreTitle, syncRestore и сверку потерянного ответа) до выноса.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const LOOKS = [['resolution', '720p'], ['vertical', 'off']];
const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));

const versions = active => [
  { id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: active === 'v1', title: 'Клип c1' },
  { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: active === 'v2', title: 'Вшитое' },
];
const onVersion = (active, extra = {}) => ({ version_id: active, active_version: active, versions: versions(active),
  title: active === 'v1' ? 'Клип c1' : 'Вшитое', url: `/files/ver-job/${active}.mp4`, ...extra });

function finishedRun() {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'ver-job')
    .replaceAll('<uuid:2>', 'ver-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  Object.assign(reply.clips[0], { versions: versions('v2'), active_version: 'v2', title: 'Вшитое', restorable: true });
  return reply;
}

// DUMP_VER=1 записывает факты вместо сверки — так сняты ожидания ниже.
const recorded = {};
const check = (name, actual) => {
  if (process.env.DUMP_VER) recorded[name] = actual;
  else assert.deepEqual(actual, EXPECTED[name], name);
};

// Что видно у открытого клипа: кнопка возврата, строка статуса, версии.
const view = page => page.evaluate(() => {
  const card = document.querySelector('#clipStage .clip:not([hidden])');
  const btn = card.querySelector('.clip__restore');
  const status = card.querySelector('.clip__title-status');
  const vers = card.querySelector('.clip__vers-status');
  return {
    restore: btn && {
      text: btn.textContent.trim(),
      shown: !btn.classList.contains('hidden'),
      armed: btn.classList.contains('is-armed'),
      disabled: btn.disabled,
    },
    status: status && { text: status.textContent, className: status.className, title: status.getAttribute('title') || null },
    active: card.querySelector('.clip__ver.is-active')?.dataset.versionId ?? null,
    versions: vers && { text: vers.textContent, className: vers.className },
    title: card.querySelector('.clip__title-input')?.value ?? null,
  };
});

test('versions and restore: ask, restore, switch, refusals and a lost reply', { timeout: 150_000 }, async t => {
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
    // Ответы возврата и переключения по очереди; 'hold' — придержать до release.
    const restores = [];
    const switches = [];
    let release = null;
    let serverActive = 'v2';
    const answer = async (queue, request) => {
      const next = queue.shift();
      if (next === 'hold') await new Promise(resolve => { release = resolve; });
      if (next === 'hold' || next === 'restored') { serverActive = 'v1'; return { status: 200, body: onVersion('v1', { restored: true }) }; }
      if (next === 'switched') { serverActive = request.postDataJSON().version_id; return { status: 200, body: onVersion(serverActive) }; }
      if (next === 'lost-restored') { serverActive = 'v1'; return { abort: 'failed' }; }
      return next;
    };
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'ver-job' } },
      'GET /api/jobs/ver-job': () => {
        const now = JSON.parse(JSON.stringify(reply));
        Object.assign(now.clips[0], onVersion(serverActive), { restorable: serverActive !== 'v1' });
        return { status: 200, body: now };
      },
      'POST /api/clips/restore-title': request => answer(restores, request),
      'POST /api/clips/switch-version': request => answer(switches, request),
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '100%'
      && document.querySelectorAll('#clipDeck .cliptile').length === 3, null, { timeout: 15_000 });
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const restore = page.locator('#clipStage .clip:not([hidden]) .clip__restore');
    const statusIs = cls => page.waitForFunction(c => document.querySelector('#clipStage .clip:not([hidden]) .clip__title-status')
      ?.classList.contains(c), cls, { timeout: 15_000 });
    const versionsSettled = () => page.waitForFunction(() => {
      const el = document.querySelector('#clipStage .clip:not([hidden]) .clip__vers-status');
      return el && !el.classList.contains('is-busy');
    }, null, { timeout: 15_000 });
    const switchTo = id => page.locator(`#clipStage .clip:not([hidden]) .clip__ver[data-version-id="${id}"]`).click();
    const waitRelease = async () => {
      for (let i = 0; !release && i < 500; i++) await new Promise(resolve => setTimeout(resolve, 20));
    };
    check('opened', await view(page));

    // Первый щелчок спрашивает, второй возвращает; пока сервер думает — «Возвращаю…».
    await restore.click();
    check('asked', await view(page));
    restores.push('hold');
    await restore.click();
    await waitRelease();
    check('restoring', await view(page));
    release(); release = null;
    await statusIs('is-success');
    check('restored', await view(page));

    // Обратно на вшитую версию — кнопка возврата снова видна.
    switches.push('switched');
    await switchTo('v2');
    await versionsSettled();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__ver.is-active')?.dataset.versionId === 'v2');
    check('switched', await view(page));

    // Отказ переключения говорит своими словами.
    switches.push({ status: 429, body: { detail: 'slow down' } });
    await switchTo('v1');
    await versionsSettled();
    check('switch refused', await view(page));

    // Возврат: точки возврата нет — 409 своими словами, кнопка уходит.
    restores.push({ status: 409, body: { detail: 'Точки возврата нет' } });
    await restore.click();
    await restore.click();
    await statusIs('is-error');
    check('restore 409', await view(page));

    // Вернём кнопку переключением и проверим сбой сервера.
    switches.push('switched');
    await switchTo('v1');
    await versionsSettled();
    switches.push('switched');
    await switchTo('v2');
    await versionsSettled();
    await page.waitForFunction(() => !document.querySelector('#clipStage .clip:not([hidden]) .clip__restore')?.classList.contains('hidden'));
    restores.push({ status: 500, body: { detail: 'ffmpeg failed' } });
    await restore.click();
    await restore.click();
    await page.waitForFunction(() => /перекодировать/.test(document.querySelector('#clipStage .clip:not([hidden]) .clip__title-status')?.textContent)
      && !document.querySelector('#clipStage .clip:not([hidden]) .clip__restore')?.disabled, null, { timeout: 15_000 });
    check('restore 500', await view(page));

    // Ответ потерян, а сервер успел вернуть: сверка с прогоном говорит «возвращено».
    restores.push('lost-restored');
    await restore.click();
    await restore.click();
    await statusIs('is-success');
    await page.waitForFunction(() => !document.querySelector('#clipStage .clip:not([hidden]) .clip__restore')?.disabled);
    check('restore lost but done', await view(page));

    if (process.env.DUMP_VER) console.log('RECORDED ' + JSON.stringify(recorded) + ' ERRORS ' + JSON.stringify(state.errors));
    assert.equal(state.seen.filter(r => r.method === 'POST' && r.path === '/api/clips/restore-title').length, 4);
    assert.equal(state.seen.filter(r => r.method === 'POST' && r.path === '/api/clips/switch-version').length, 4);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await closeBrowserSite(browser, site);
  }
});

// Записано на старом коде (legacy.js держит переключение, возврат и сверку),
// этап 5, порция 5.6.3, на 350b1df; три записи подряд совпали. Намеренное
// отличие (перенос в модуль), в старой записи было иначе:
// - restore lost but done: у сообщения об успехе нет подсказки — старый код
//   оставлял на нём причину прошлого отказа («HTTP 500»).
// - restore 500: подсказка — код, который прислал сервер («ffmpeg failed»), а
//   не «HTTP 500»: потерянный 5xx-ответ несёт свой detail (315e0c6, как P).
const EXPECTED = {
 "opened": {
  "restore": {
   "text": "Вернуть исходное видео",
   "shown": true,
   "armed": false,
   "disabled": false
  },
  "status": {
   "text": "",
   "className": "clip__title-status",
   "title": null
  },
  "active": "v2",
  "versions": {
   "text": "",
   "className": "clip__vers-status"
  },
  "title": "Вшитое"
 },
 "asked": {
  "restore": {
   "text": "Вернуть? Вшитый заголовок пропадёт, название станет прежним",
   "shown": true,
   "armed": true,
   "disabled": false
  },
  "status": {
   "text": "",
   "className": "clip__title-status",
   "title": null
  },
  "active": "v2",
  "versions": {
   "text": "",
   "className": "clip__vers-status"
  },
  "title": "Вшитое"
 },
 "restoring": {
  "restore": {
   "text": "Возвращаю…",
   "shown": true,
   "armed": true,
   "disabled": true
  },
  "status": {
   "text": "",
   "className": "clip__title-status",
   "title": null
  },
  "active": "v2",
  "versions": {
   "text": "",
   "className": "clip__vers-status"
  },
  "title": "Вшитое"
 },
 "restored": {
  "restore": {
   "text": "Вернуть исходное видео",
   "shown": false,
   "armed": false,
   "disabled": false
  },
  "status": {
   "text": "✓ Возвращено исходное видео",
   "className": "clip__title-status is-success",
   "title": null
  },
  "active": "v1",
  "versions": {
   "text": "",
   "className": "clip__vers-status"
  },
  "title": "Клип c1"
 },
 "switched": {
  "restore": {
   "text": "Вернуть исходное видео",
   "shown": true,
   "armed": false,
   "disabled": false
  },
  "status": {
   "text": "✓ Возвращено исходное видео",
   "className": "clip__title-status is-success",
   "title": null
  },
  "active": "v2",
  "versions": {
   "text": "",
   "className": "clip__vers-status"
  },
  "title": "Вшитое"
 },
 "switch refused": {
  "restore": {
   "text": "Вернуть исходное видео",
   "shown": true,
   "armed": false,
   "disabled": false
  },
  "status": {
   "text": "✓ Возвращено исходное видео",
   "className": "clip__title-status is-success",
   "title": null
  },
  "active": "v2",
  "versions": {
   "text": "Не удалось переключить: Слишком часто — попробуйте через несколько минут.",
   "className": "clip__vers-status is-error"
  },
  "title": "Вшитое"
 },
 "restore 409": {
  "restore": {
   "text": "Вернуть исходное видео",
   "shown": false,
   "armed": false,
   "disabled": false
  },
  "status": {
   "text": "Не удалось вернуть: Точки возврата нет",
   "className": "clip__title-status is-error",
   "title": "Точки возврата нет"
  },
  "active": "v2",
  "versions": {
   "text": "Не удалось переключить: Слишком часто — попробуйте через несколько минут.",
   "className": "clip__vers-status is-error"
  },
  "title": "Вшитое"
 },
 "restore 500": {
  "restore": {
   "text": "Вернуть исходное видео",
   "shown": true,
   "armed": false,
   "disabled": false
  },
  "status": {
   "text": "Не удалось вернуть: сервер не смог перекодировать видео. Подробности — в журнале сервера.",
   "className": "clip__title-status is-error",
   "title": "ffmpeg failed"
  },
  "active": "v2",
  "versions": {
   "text": "",
   "className": "clip__vers-status"
  },
  "title": "Вшитое"
 },
 "restore lost but done": {
  "restore": {
   "text": "Вернуть исходное видео",
   "shown": false,
   "armed": false,
   "disabled": false
  },
  "status": {
   "text": "✓ Возвращено исходное видео",
   "className": "clip__title-status is-success",
   "title": null
  },
  "active": "v1",
  "versions": {
   "text": "",
   "className": "clip__vers-status"
  },
  "title": "Клип c1"
 }
};
