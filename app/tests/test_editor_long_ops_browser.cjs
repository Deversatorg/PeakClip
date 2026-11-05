// Stage 5.7 D: closing the clip dialog must leave requests and timers alive.
// These four behaviors are recorded before the operations move to the provider.
const { test, after } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));
const LOOKS = [['resolution', '720p'], ['vertical', 'off']];
const recorded = {};
after(() => {
  if (process.env.DUMP_EDITOR_LONG_OPS) fs.writeFileSync(process.env.DUMP_EDITOR_LONG_OPS,
    JSON.stringify(recorded, null, 2) + '\n');
});

function jobReply(jobId) {
  const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
  return JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', jobId)
    .replaceAll('<uuid:2>', `${jobId}-run`).replaceAll('<ts>', '2026-10-21T19:00:00Z'));
}

function held() {
  let release;
  let started;
  const gate = new Promise(resolve => { release = resolve; });
  const seen = new Promise(resolve => { started = resolve; });
  const waitStarted = async () => {
    let timer;
    try {
      return await Promise.race([seen, new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error('the pending request did not start')), 10_000);
      })]);
    } finally { clearTimeout(timer); }
  };
  return { gate, waitStarted, release: () => release(), started: () => started() };
}

async function open(t, jobId, handlers, reply = jobReply(jobId)) {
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
  const show = async key => {
    await page.locator(`#clipDeck .cliptile[data-server-key="${key}"]`).click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
  };
  const hide = async () => {
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
  };
  return { page, state, show, hide, close: async () => { await closeBrowserSite(browser, site); } };
}

test('a title burn finishes after its dialog closes and is visible when reopened', { timeout: 90_000 }, async t => {
  const request = held();
  let sent = 0;
  const opened = await open(t, 'long-burn', {
    'POST /api/clips/rerender-title': async call => {
      sent++;
      request.started();
      await request.gate;
      const body = call.postDataJSON();
      return { status: 200, body: { version_id: 'v2', active_version: 'v2',
        versions: [{ id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: true }],
        url: '/files/long-burn/burned.mp4', title: body.new_title } };
    },
  });
  if (!opened) return;
  const { page, state, show, hide, close } = opened;
  try {
    await show('uid-c1');
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__title-input').fill('После закрытия');
    await Promise.all([card.locator('.clip__title-input').press('Control+Enter'), request.waitStarted()]);
    await hide();
    request.release();
    await page.locator('#clipsList .clip[data-server-key="uid-c1"] .clip__title-status.is-success')
      .waitFor({ state: 'attached', timeout: 15_000 });
    await show('uid-c1');
    const url = await card.locator('.clip__title-input').getAttribute('data-url');
    assert.match(url, /burned\.mp4/);
    assert.equal(sent, 1);
    recorded.title = { sent, url: new URL(url, 'http://localhost').pathname };
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally { request.release(); await close(); }
});

test('framing finishes after its dialog closes and restores the new version', { timeout: 90_000 }, async t => {
  const request = held();
  let sent = 0;
  const opened = await open(t, 'long-frame', {
    'POST /api/clips/rerender-framing': async () => {
      sent++;
      request.started();
      await request.gate;
      return { status: 200, body: { ok: true, version_id: 'v2', active_version: 'v2', mode: 'blur',
        template: 'blur', vertical_url: '/files/long-frame/vertical-v2.mp4',
        versions: [{ id: 'v2', version_id: 'v2', n: 2, kind: 'framing', active: true }] } };
    },
  });
  if (!opened) return;
  const { page, state, show, hide, close } = opened;
  try {
    await show('uid-c1');
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="frame"]').click();
    await card.locator('.clip__framing-mode-btn[data-mode="blur"]').click();
    await Promise.all([card.locator('.btn--rerender-framing').click(), request.waitStarted()]);
    await hide();
    request.release();
    await page.locator('#clipsList .clip[data-server-key="uid-c1"] .clip__framing-status.is-success')
      .waitFor({ state: 'attached', timeout: 15_000 });
    await show('uid-c1');
    const vurl = await card.locator('.clip__title-input').getAttribute('data-vurl');
    assert.match(vurl, /vertical-v2\.mp4/);
    assert.equal(sent, 1);
    recorded.frame = { sent, vurl: new URL(vurl, 'http://localhost').pathname };
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally { request.release(); await close(); }
});

test('a pending deletion can be undone after the dialog closes', { timeout: 90_000 }, async t => {
  const opened = await open(t, 'long-delete', {});
  if (!opened) return;
  const { page, state, show, hide, close } = opened;
  try {
    await show('uid-c1');
    await page.clock.install();
    await page.locator('#clipStageDelete').click();
    await page.locator('#clipToasts .cliptoast__undo').waitFor();
    await hide();
    await page.waitForFunction(() => document.getElementById('clipToasts')?.parentElement === document.body);
    await page.locator('#clipToasts .cliptoast__undo').click();
    await page.clock.fastForward(5_001);
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').waitFor();
    await show('uid-c1');
    const deletes = state.seen.filter(item => item.method === 'DELETE');
    assert.deepEqual(deletes, []);
    recorded.delete = { restored: true, requests: deletes.length };
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally { await close(); }
});

test('extension polling continues after closing the dialog and shows a replacement on reopen', { timeout: 90_000 }, async t => {
  const reply = jobReply('long-ext');
  const replacement = structuredClone(reply.clips[1]);
  Object.assign(replacement, { uid: 'uid-c4', candidate_id: 'cand-c4', title: 'Готовая замена',
    clip: 'clip_004.mp4', url: '/files/long-ext/clip_004.mp4' });
  const accepted = JSON.parse(JSON.stringify(fixture('POST /api/jobs/{job_id}/clips/{key}/replace', 'ok').response)
    .replaceAll('<uuid:2>', 'ext-r').replaceAll('<op-id:1>', 'r1').replaceAll('uid-c1', 'uid-c2'));
  const op = accepted.body.ops[0];
  let phase = 'idle';
  const opened = await open(t, 'long-ext', {
    'GET /api/jobs/long-ext': () => ({ status: 200, body: phase === 'idle' ? reply : phase === 'working'
      ? { ...reply, extension: { id: 'ext-r', status: 'running', ops: [{ ...op, state: 'working' }] } }
      : { ...reply, clips: [reply.clips[0], replacement, reply.clips[2]],
        extension: { id: 'ext-r', status: 'done', ops: [{ ...op, state: 'done', result_uid: 'uid-c4' }] } } }),
    'POST /api/jobs/long-ext/clips/uid-c2/replace': () => { phase = 'working'; return accepted; },
  }, reply);
  if (!opened) return;
  const { page, state, show, hide, close } = opened;
  try {
    await show('uid-c2');
    await page.locator('#clipStageReplace').click();
    await page.locator('#clipDeck .cliptile--replacing[data-server-key="uid-c2"]').waitFor({ timeout: 10_000 });
    await hide();
    phase = 'done';
    await page.locator('#clipDeck .cliptile[data-server-key="uid-c4"]').waitFor({ timeout: 10_000 });
    await show('uid-c4');
    assert.equal(await page.locator('#clipStage .clip:not([hidden])').getAttribute('data-server-key'), 'uid-c4');
    const polls = state.seen.filter(item => item.method === 'GET' && item.path === '/api/jobs/long-ext').length;
    assert.ok(polls >= 2);
    recorded.extension = { replacement: 'uid-c4', polled: polls >= 2 };
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally { await close(); }
});
