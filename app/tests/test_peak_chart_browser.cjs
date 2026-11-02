// Этап 5, порция 5.4: график пиков. Сценарий записан на старом коде
// (legacy.js рисует график) до переноса на React и затем принимает перенос.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const LOOKS = [['resolution', '720p'], ['vertical', 'off']];

function finishedRun() {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'peak-job')
    .replaceAll('<uuid:2>', 'peak-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  // В эталоне момент стоит на 310-й секунде, а клип — на 300-й: больше трёх
  // секунд допуска, и номер не нашёл бы клип. Моменты — на секундах клипов.
  // Процентиль в эталоне — 98.5, а сервер отдаёт долю (analyzer.py, rank pct=True).
  reply.progress.moments.forEach((m, i) => { m.at = [300, 600, 900][i]; m.percentile /= 100; });
  return reply;
}

// Наблюдаемое состояние графика одним снимком: то, что видит и чем пользуется человек.
// DUMP_PEAKS=1 записывает факты вместо сверки — так сняты ожидания ниже.
const recorded = {};
const check = (name, actual) => {
  if (process.env.DUMP_PEAKS) recorded[name] = actual;
  else assert.deepEqual(actual, EXPECTED[name], name);
};

// Указатель ведётся к номеру по шагам, как рука: одиночный прыжок не всегда
// даёт ту же цепочку pointerover/pointermove.
async function pointAt(page, locator) {
  const box = await locator.boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 4 });
}

const snapshot = page => page.evaluate(() => {
  const text = sel => document.querySelector(sel)?.textContent?.trim() ?? null;
  const readout = document.querySelector('#momentsReadout');
  return {
    tab: !document.querySelector('#tabPeaks')?.classList.contains('hidden'),
    count: text('#momentsCount'),
    title: text('#momentsTitle'),
    curve: document.querySelector('#momentsRail')?.classList.contains('has-curve') ?? null,
    paths: document.querySelectorAll('#momentsPlot path').length,
    typical: document.querySelectorAll('#momentsPlot .peakchart__typical').length,
    pins: [...document.querySelectorAll('#momentsTrack .peakpin')].map(pin => ({
      badge: pin.querySelector('.peakpin__badge')?.textContent, top: pin.classList.contains('peakpin--top'),
      on: pin.classList.contains('is-on'), label: pin.getAttribute('aria-label'),
    })),
    axis: [...document.querySelectorAll('#momentsAxis .peakchart__tick')].map(tick => tick.textContent),
    readout: readout ? [...readout.children].map(child => child.textContent) : null,
    prev: document.querySelector('#momentsPrev')?.disabled ?? null,
    next: document.querySelector('#momentsNext')?.disabled ?? null,
    open: document.querySelector('#momentsOpen') ? !document.querySelector('#momentsOpen').hidden : null,
    spot: document.querySelector('#momentsSpot')?.classList.contains('is-on') ?? null,
  };
});

test('peak chart: curve, pins, readout, steps, hover, cursor, open clip, language', { timeout: 90_000 }, async t => {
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
      'POST /api/jobs': { status: 202, body: { job_id: 'peak-job' } },
      'GET /api/jobs/peak-job': { status: 200, body: finishedRun() },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')) }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length >= 3
      && document.querySelectorAll('#momentsTrack .peakpin').length === 3, null, { timeout: 10_000 });

    const closed = await snapshot(page);
    assert.equal(closed.tab, true);
    await page.locator('#tabPeaks').click();
    await page.locator('#panePeaks').waitFor({ state: 'visible' });
    const opened = await snapshot(page);
    check('opened', opened);

    await page.locator('#momentsNext').click();
    const stepped = await snapshot(page);
    check('stepped', { readout: stepped.readout, prev: stepped.prev, next: stepped.next,
      on: stepped.pins.map(p => p.on) });

    // Фокус на третьем номере показывает его (тот же обработчик, что у
    // наведения); уход фокуса с графика — снова выбранный (второй). Мышью этот
    // шаг в безголовом браузере неустойчив: одиночный указатель иногда не даёт
    // той же цепочки pointerover, а фокус детерминирован и проверяет клавиатуру.
    // Неподвижная мышь над графиком получает от браузера события указателя при
    // сдвиге разметки и возвращала бы показ к выбранному — уводим её.
    await page.mouse.move(5, 5);
    await page.locator('#momentsTrack .peakpin').nth(2).focus();
    check('hovered', (await snapshot(page)).readout);
    await page.locator('#url').focus();
    check('left', (await snapshot(page)).readout);

    // Перекрестие над кривой: время и уровень у точки.
    // Событие — прямо на кривую: проверяется расчёт времени и уровня, а не то,
    // какой слой окажется под движущимся указателем (линия перекрестия едет с ним).
    await page.evaluate(() => {
      const track = document.querySelector('#momentsTrack').getBoundingClientRect();
      const svg = document.querySelector('#momentsFrame svg');
      svg.dispatchEvent(new PointerEvent('pointermove', { bubbles: true,
        clientX: track.left + track.width * 0.5, clientY: track.top + track.height * 0.7 }));
    });
    const cursor = await page.evaluate(() => ({
      shown: !document.querySelector('#momentsCursor')?.hidden,
      time: document.querySelector('#momentsCursorTime')?.textContent,
      level: document.querySelector('#momentsCursorLevel')?.textContent,
    }));
    check('cursor', cursor);

    // «Открыть клип» и нажатие на номер открывают клип своего момента.
    await page.locator('#momentsOpen').click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const openedKey = await page.evaluate(() => document.querySelector('#clipStage .clip:not([hidden])')?.dataset.eventSec);
    assert.equal(openedKey, '600');
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    // Окно, открытое в первые ~250 мс после закрытия, тут же закрывается снова —
    // и с графика, и с плитки (находка 5.4 для окна, порция 5.6). Здесь
    // проверяется график, поэтому ждём конца уборки окна.
    await page.waitForTimeout(600);
    // Реакция на нажатие: событие на сам номер, без ожидания конца анимации
    // отметки (peak-pin-in покачивает её на 1–2 px, и «стабильной» она для
    // Playwright не становится).
    await page.locator('#momentsTrack .peakpin').nth(0).locator('.peakpin__badge').dispatchEvent('click');
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    assert.equal(await page.evaluate(() => document.querySelector('#clipStage .clip:not([hidden])')?.dataset.eventSec), '300');
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);

    // Смена языка перерисовывает подписи графика, выбор остаётся.
    await page.evaluate(() => window.setLanguage('en'));
    // Старый график перерисовывался внутри setLanguage, React — следующим тактом.
    await page.waitForFunction(() => document.querySelector('#momentsTitle')?.textContent !== 'Активность чата по ходу записи',
      null, { timeout: 3000 }).catch(() => {});
    const english = await snapshot(page);
    check('english', { title: english.title, readout: english.readout, axis: english.axis });
    if (process.env.DUMP_PEAKS) console.log('RECORDED ' + JSON.stringify(recorded) + ' ERRORS ' + JSON.stringify(state.errors));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

// Записано на старом коде (legacy.js рисует график), этап 5, порция 5.4.
const EXPECTED = {
  opened: {
    tab: true,
    count: '3',
    title: 'Активность чата по ходу записи',
    curve: true,
    paths: 4,
    typical: 1,
    pins: [
      {
        badge: '1',
        top: true,
        on: true,
        label: 'Место 1, 0:05:00. #1 · 0:05:00 · 30 с · сильнее 99% записи · 48 в реакции'
      },
      {
        badge: '2',
        top: false,
        on: false,
        label: 'Место 2, 0:10:00. #2 · 0:10:00 · 30 с · сильнее 98% записи · 37 в реакции'
      },
      {
        badge: '3',
        top: false,
        on: false,
        label: 'Место 3, 0:15:00. #3 · 0:15:00 · 30 с · сильнее 97% записи · 29 в реакции'
      }
    ],
    axis: [
      '0:00',
      '30:00',
      '1:00:00',
      '1:30:00',
      '2:00:00'
    ],
    readout: [
      '1',
      '0:05:00',
      'клип 30 ссильнее 99% записи48 в реакции'
    ],
    prev: true,
    next: false,
    open: true,
    spot: true
  },
  stepped: {
    readout: [
      '2',
      '0:10:00',
      'клип 30 ссильнее 98% записи37 в реакции'
    ],
    prev: false,
    next: false,
    on: [
      false,
      true,
      false
    ]
  },
  hovered: [
    '3',
    '0:15:00',
    'клип 30 ссильнее 97% записи29 в реакции'
  ],
  left: [
    '2',
    '0:10:00',
    'клип 30 ссильнее 98% записи37 в реакции'
  ],
  cursor: {
    shown: true,
    time: '1:00:00',
    level: '27% от пика'
  },
  english: {
    title: 'Chat activity across the recording',
    readout: [
      '1',
      '0:05:00',
      '30 s clipstronger than 99% of the recording48 reacted'
    ],
    axis: [
      '0:00',
      '30:00',
      '1:00:00',
      '1:30:00',
      '2:00:00'
    ]
  }
};
