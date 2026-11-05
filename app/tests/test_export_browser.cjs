const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');
// Каждый сценарий запускает прогон с одним видом: 720p, без вертикали.
const LOOKS = [['resolution', '720p'], ['vertical', 'off']];

// Baseline for step 8 (export) on the current code: what a person gets from
// the download button, the source item and burn-and-download. The scenarios
// check the saved file, its name, the requests and the status line, not how
// the page moves the bytes, so they stay valid when 8c drops the blob path.

const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));

function jobReply(jobId, change = clip => clip) {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', jobId)
    .replaceAll('<uuid:2>', `${jobId}-run`).replaceAll('<ts>', '2026-10-21T19:00:00Z'));
  reply.clips = reply.clips.map((clip, index) => index === 0 ? change(clip) : clip);
  return reply;
}

/** Open the first clip of a finished job; `handlers` add or override API answers. */
async function openClip(t, jobId, reply, handlers = {}, files = route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO })) {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return null; }
  const site = await startSite();
  const browser = await playwright.chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block', acceptDownloads: true });
  const state = await mockHome(page, site.base, {
    'POST /api/jobs': { status: 202, body: { job_id: jobId } },
    [`GET /api/jobs/${jobId}`]: { status: 200, body: reply },
    ...handlers,
  });
  await page.route('**/files/**', files);
  await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
  await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '100%', null, { timeout: 15_000 });
  await page.locator('#clipDeck .cliptile').first().click();
  await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
  const card = page.locator('#clipStage .clip:not([hidden])');
  const close = async () => { await closeBrowserSite(browser, site); };
  return { page, card, state, close };
}

const posts = (state, path) => state.seen.filter(request => request.method === 'POST' && request.path === path).length;

test('export controls retain their link, title, and menu when the card is edited', { timeout: 90_000 }, async t => {
  const reply = jobReply('export-card-job', clip => ({ ...clip, files: { horizontal: 'f-card' } }));
  const opened = await openClip(t, 'export-card-job', reply);
  if (!opened) return;
  const { page, card, state, close } = opened;
  try {
    const snapshot = async () => card.locator('.clip__cta').evaluate(root => ({
      href: root.querySelector('.clip__download')?.getAttribute('href'),
      filename: root.querySelector('.clip__download')?.getAttribute('download'),
      label: root.querySelector('.clip__dl-label')?.textContent,
      expanded: root.querySelector('.clip__dl-more')?.getAttribute('aria-expanded'),
      actions: Array.from(root.querySelectorAll('[data-dl-act]'), item => item.getAttribute('data-dl-act')),
    }));
    const before = await snapshot();
    await card.locator('.clip__title-input').fill('Новое имя');
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__download')
      ?.getAttribute('download') === 'Новое имя.mp4');
    const edited = await snapshot();
    await card.locator('.clip__dl-more').click();
    const openedMenu = await snapshot();
    assert.equal(before.expanded, 'false');
    assert.equal(edited.filename, 'Новое имя.mp4');
    assert.equal(edited.href, before.href);
    assert.equal(openedMenu.expanded, 'true');
    assert.deepEqual(openedMenu.actions, ['burn', 'burn-all', 'source']);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
    if (process.env.DUMP_EXPORT_CARD) fs.writeFileSync(process.env.DUMP_EXPORT_CARD,
      JSON.stringify({ before, edited, openedMenu }, null, 2) + '\n');
  } finally {
    await close();
  }
});

test('download without edits sends one download signal and saves the clip under its title', { timeout: 90_000 }, async t => {
  const reply = jobReply('export-plain-job', clip => ({ ...clip, files: { horizontal: 'f-1' } }));
  const opened = await openClip(t, 'export-plain-job', reply, {
    'POST /api/clips/f-1/download': { status: 200, body: { url: '/files/export-plain-job/signed.mp4?sig=1' } },
  });
  if (!opened) return;
  const { page, card, state, close } = opened;
  try {
    const button = card.locator('.clip__download');
    assert.equal(await button.evaluate(node => node.classList.contains('is-burn')), false, 'a fresh clip has nothing to burn');
    const title = (await card.locator('.clip__title-input').inputValue()).trim();
    const saved = page.waitForEvent('download');
    await button.click();
    const download = await saved;
    assert.equal(download.suggestedFilename(), `${title}.mp4`, 'the file is named after the clip title');
    assert.equal(posts(state, '/api/clips/f-1/download'), 1, 'one click is one download signal');
    assert.equal(posts(state, '/api/clips/rerender-title'), 0, 'nothing to burn — no render');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await close();
  }
});

test('a refused file shows the status line instead of a storage error page', { timeout: 90_000 }, async t => {
  const reply = jobReply('export-refused-job', clip => ({ ...clip, files: { horizontal: 'f-2' } }));
  const opened = await openClip(t, 'export-refused-job', reply, {
    'POST /api/clips/f-2/download': { status: 200, body: { url: '/files/export-refused-job/expired.mp4?sig=old' } },
  }, route => route.request().url().includes('expired.mp4')
    ? route.fulfill({ status: 403, contentType: 'application/xml', body: '<Error><Code>AccessDenied</Code></Error>' })
    : route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
  if (!opened) return;
  const { page, card, state, close } = opened;
  try {
    const pagesBefore = page.context().pages().length;
    await card.locator('.clip__download').click();
    const status = card.locator('.clip__title-status.is-error');
    await status.waitFor();
    assert.match(await status.textContent(), /Файл не скачался/);
    assert.equal(page.context().pages().length, pagesBefore, 'no tab with the storage error opens');
    assert.deepEqual(state.errors, []);
  } finally {
    await close();
  }
});

test('a failed download-link request keeps the editor open instead of following its inline media URL',
  { timeout: 90_000 }, async t => {
    const reply = jobReply('export-inline-job', clip => ({ ...clip,
      url: 'https://storage.example/files/inline.mp4?sig=1', files: { horizontal: 'f-inline' } }));
    const opened = await openClip(t, 'export-inline-job', reply, {
      'POST /api/clips/f-inline/download': { status: 500, body: { detail: 'storage unavailable' } },
      'GET /api/clips/source': { status: 404, body: { detail: 'clean master unavailable' } },
    }, route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO,
      headers: { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'Range' } }));
    if (!opened) return;
    const { page, card, state, close } = opened;
    try {
      const before = page.url();
      await card.locator('.clip__download').click();
      await page.waitForTimeout(1000);
      assert.equal(page.url(), before, 'the inline storage URL must not replace the editor');
      assert.match(await card.locator('.clip__title-status.is-error').textContent(), /Файл не скачался/);
      assert.equal(posts(state, '/api/clips/f-inline/download'), 1);
      assert.deepEqual(state.errors, []);
      assert.deepEqual(state.unexpected, []);
    } finally {
      await close();
    }
  });

test('a network failure during the Range check still downloads the fresh attachment link',
  { timeout: 90_000 }, async t => {
    const reply = jobReply('export-range-job', clip => ({ ...clip, files: { horizontal: 'f-range' } }));
    let failedChecks = 0;
    const opened = await openClip(t, 'export-range-job', reply, {
      'POST /api/clips/f-range/download': { status: 200, body: {
        url: 'https://storage.example/files/export-range-job/attachment.mp4?token=1',
      } },
    }, route => {
      const request = route.request();
      if (request.url().includes('attachment.mp4') && request.resourceType() === 'fetch'
        && request.headers().range === 'bytes=0-0') {
        failedChecks++;
        return route.abort('failed');
      }
      return route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO,
        headers: { 'Content-Disposition': 'attachment; filename="range-fallback.mp4"' } });
    });
    if (!opened) return;
    const { page, card, state, close } = opened;
    try {
      const before = page.url();
      const saved = page.waitForEvent('download', { timeout: 10_000 });
      await card.locator('.clip__download').click();
      const download = await saved;
      assert.equal(download.suggestedFilename(), 'range-fallback.mp4');
      assert.equal(page.url(), before, 'the editor remains open');
      assert.equal(failedChecks, 1, 'the preflight failed once');
      assert.equal(posts(state, '/api/clips/f-range/download'), 1);
      assert.deepEqual(state.errors, []);
      assert.deepEqual(state.unexpected, []);
    } finally {
      await close();
    }
  });

test('burn and download sends one render, then saves the burned file', { timeout: 90_000 }, async t => {
  const reply = jobReply('export-burn-job', clip => ({ ...clip,
    versions: [{ id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true }], active_version: 'v1' }));
  let renders = 0;
  const opened = await openClip(t, 'export-burn-job', reply, {
    'POST /api/clips/rerender-title': () => {
      renders++;
      return { status: 200, body: { version_id: 'v2', active_version: 'v2',
        versions: [{ id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: false },
          { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: true }],
        url: '/files/export-burn-job/rendered.mp4', title: 'Burned title' } };
    },
  });
  if (!opened) return;
  const { page, card, state, close } = opened;
  try {
    const field = card.locator('.clip__title-input');
    await field.fill('Burned title');
    const button = card.locator('.clip__download');
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__download')
      ?.classList.contains('is-burn'));
    const saved = page.waitForEvent('download');
    await button.click();
    const download = await saved;
    assert.equal(renders, 1, 'one click is one render');
    assert.equal(download.suggestedFilename(), 'Burned title.mp4');
    assert.equal(await button.evaluate(node => node.classList.contains('is-burn')), false, 'after the burn the window matches the file');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await close();
  }
});

test('burn all sends one render per unburned clip and leaves untouched clips alone', { timeout: 90_000 }, async t => {
  const reply = jobReply('export-batch-job');
  reply.clips = reply.clips.map(clip => ({ ...clip,
    versions: [{ id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true }], active_version: 'v1' }));
  const burned = [];
  const opened = await openClip(t, 'export-batch-job', reply, {
    'POST /api/clips/rerender-title': request => {
      const body = request.postDataJSON();
      burned.push(body.clip_url);
      return { status: 200, body: { version_id: 'v2', active_version: 'v2',
        versions: [{ id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: false },
          { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: true }],
        url: String(body.clip_url).replace(/\.mp4$/, '-burned.mp4'), title: body.new_title } };
    },
  });
  if (!opened) return;
  const { page, card, state, close } = opened;
  try {
    assert.ok(reply.clips.length >= 3, 'two edited clips and at least one untouched');
    const edited = [];
    for (const title of ['First edit', 'Second edit']) {
      const key = await card.getAttribute('data-clip-key');
      await card.locator('.clip__title-input').fill(title);
      await page.waitForFunction(k => document.querySelector(`#clipsList .clip[data-clip-key="${k}"] .clip__download`)
        ?.classList.contains('is-burn'), key);
      edited.push(key);
      await page.locator('#clipStageNext').click();
      await page.waitForFunction(k => document.querySelector('#clipStage .clip:not([hidden])')?.dataset.clipKey !== k, key);
    }
    await card.locator('.clip__dl-more').click();
    await card.locator('.clip__dl-item[data-dl-act="burn-all"]').click();
    await page.waitForFunction(() => /Вшито во все клипы/.test(document.querySelector('#clipStage .clip:not([hidden]) .clip__title-status')?.textContent || ''));
    assert.equal(burned.length, 2, 'one render per clip with unburned edits, none for the untouched one');
    assert.equal(new Set(burned).size, 2, 'each edited clip is burned once');
    for (const key of edited) {
      assert.equal(await page.locator(`#clipsList .clip[data-clip-key="${key}"] .clip__download`)
        .evaluate(node => node.classList.contains('is-burn')), false, 'the burned clip now matches its file');
    }
    assert.match(await card.locator('.clip__title-status').textContent(), /\(2\)/);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await close();
  }
});

test('the source item downloads the clean master named after the clip', { timeout: 90_000 }, async t => {
  const opened = await openClip(t, 'export-source-job', jobReply('export-source-job'));
  if (!opened) return;
  const { page, card, state, close } = opened;
  await page.route('**/api/clips/source?**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
  try {
    const title = (await card.locator('.clip__title-input').inputValue()).trim();
    await card.locator('.clip__dl-more').click();
    const saved = page.waitForEvent('download');
    const asked = page.waitForRequest(request => request.url().includes('/api/clips/source?'));
    await card.locator('.clip__dl-item[data-dl-act="source"]').click();
    const download = await saved;
    assert.equal(download.suggestedFilename(), `${title} — исходник.mp4`);
    const source = new URL((await asked).url());
    assert.equal(source.searchParams.get('target'), 'horizontal', 'the clean master comes from the source route');
    assert.equal(posts(state, '/api/clips/rerender-title'), 0);
    assert.deepEqual(state.errors, []);
  } finally {
    await close();
  }
});

test('a plain download link reaches the shared document handler', { timeout: 90_000 }, async t => {
  let rangeChecks = 0;
  const opened = await openClip(t, 'export-document-job', jobReply('export-document-job'), {}, route => {
    if (route.request().url().includes('/direct.mp4')) {
      if (route.request().resourceType() === 'fetch'
        && route.request().headers().range === 'bytes=0-0') rangeChecks++;
      return route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO,
        headers: { 'Content-Disposition': 'attachment; filename="direct.mp4"' } });
    }
    return route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO });
  });
  if (!opened) return;
  const { page, state, close } = opened;
  try {
    await page.evaluate(() => {
      const link = document.createElement('a');
      link.id = 'export-document-link';
      link.href = '/files/export-document-job/direct.mp4';
      link.download = 'direct.mp4';
      link.textContent = 'Download direct clip';
      document.body.appendChild(link);
    });
    const saved = page.waitForEvent('download', { timeout: 8_000 });
    await page.evaluate(() => document.querySelector('#export-document-link').click());
    assert.equal((await saved).suggestedFilename(), 'direct.mp4');
    assert.equal(rangeChecks, 1, 'the shared handler checks the file before downloading');
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await close();
  }
});
