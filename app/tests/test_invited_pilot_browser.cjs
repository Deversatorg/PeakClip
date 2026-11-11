// Browser smoke for the first invited-user journey.
//
// Run with Playwright installed and its browser available:
//   node --test app/tests/test_invited_pilot_browser.cjs
//
// This test serves the real Vite/React frontend and drives a real Chromium
// page. It stubs the API, email delivery, source media, queue/GPU processing,
// and rerender output so no external host or GPU is contacted.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { closeBrowserSite, stopChild } = require('../../frontend/tools/browser/harness.cjs');
const { createServer } = require('node:net');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '../..');
const FRONTEND = path.join(ROOT, 'frontend');
const VITE = path.join(FRONTEND, 'node_modules/vite/bin/vite.js');

// Only the server API. A glob like '**/api/**' also caught Vite's own source
// modules under /src/shared/api/ after the merge and served them as JSON.
const isApi = (url) => url.pathname.startsWith('/api/');

function playwrightModule() {
  const candidates = [process.env.PEAKCLIP_PLAYWRIGHT_PATH, 'playwright']
    .filter(Boolean);
  for (const candidate of candidates) {
    try { return require(candidate); } catch { /* try next */ }
  }
  return null;
}

async function freePort() {
  const server = createServer();
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  const { port } = server.address();
  await new Promise((resolve) => server.close(resolve));
  return port;
}

async function waitForServer(url, child) {
  const deadline = Date.now() + 20_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) throw new Error(`Vite exited early (${child.exitCode})`);
    try {
      const response = await fetch(url);
      if (response.ok) return;
    } catch { /* Vite is still starting */ }
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error('Vite did not become ready within 20 seconds');
}

test('invited pilot can verify, launch a source, see a result, and rerender it', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  try {
    await waitForServer(`${base}/signup`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();

    const account = {
      name: 'Pilot User', email: 'pilot@example.com', createdAt: '2026-10-12T10:00:00Z',
      fresh: true, role: 'user', plan: 'free', emailVerified: false,
      hasPassword: true, providers: [],
    };
    const state = {
      account,
      verified: false,
      signupBody: null,
      verificationBody: null,
      launchBody: null,
      launchCount: 0,
      queueErrors: ['queue_full', 'queue_unavailable'],
      rerenderBody: null,
      statusReads: 0,
      deleteBody: null,
      deleteCount: 0,
    };
    const jobId = 'pilot-smoke-run-1';

    await page.route(isApi, async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const pathname = url.pathname;
      const method = request.method();
      const json = (body, status = 200) => route.fulfill({
        status,
        contentType: 'application/json',
        body: JSON.stringify(body),
      });

      if (pathname === '/api/health' && method === 'GET') {
        return json({ ok: true, auth: true, lab: false, google: false, pilotPaused: false,
          asr: true, model: { available: true }, cv: true });
      }
      if (pathname === '/api/auth/legal' && method === 'GET') {
        return json({ published: true, termsVersion: 'pilot-terms-v1',
          termsUrl: 'https://pilot.example/terms', privacyUrl: 'https://pilot.example/privacy' });
      }
      if (pathname === '/api/auth/me' && method === 'GET') {
        if (!state.account) return json({ detail: 'Нужно войти' }, 401);
        return json({ ...state.account, emailVerified: state.verified });
      }
      if (pathname === '/api/auth/account/delete' && method === 'POST') {
        state.deleteBody = request.postDataJSON();
        state.deleteCount += 1;
        state.account = null;
        return route.fulfill({ status: 204, body: '' });
      }
      if (pathname === '/api/auth/signup' && method === 'POST') {
        state.signupBody = request.postDataJSON();
        state.account = { ...account, name: state.signupBody.name,
          email: state.signupBody.email, fresh: true };
        state.verified = false;
        return json(state.account, 201);
      }
      if (pathname === '/api/auth/email/verify' && method === 'POST') {
        state.verificationBody = request.postDataJSON();
        state.verified = true;
        state.account = { ...state.account, fresh: false };
        return json({ email: state.account.email });
      }
      if (pathname === '/api/account/quota' && method === 'GET') {
        return json({ unlimited: false, plan: { id: 'free', title: 'Free',
          monthlyMinutes: 120, maxVodMinutes: 60, maxClips: 3, maxHeight: 720,
          retentionDays: 7 }, remainingMinutes: 120, usedMinutes: 0,
          reservedMinutes: 0, resetsAt: '2026-11-01T00:00:00Z' });
      }
      if (pathname === '/api/account/active-job' && method === 'GET') {
        if (state.statusReads >= 6 && state.statusReads < 10) {
          return json({ job: { jobId, status: 'publishing', percent: 98,
            queuedAt: '2026-10-12T10:00:00Z' } });
        }
        return json({ job: null });
      }
      if (pathname === '/api/jobs/active' && method === 'GET') return json({ job: null });
      if (pathname === '/api/model/status' && method === 'GET') {
        return json({ available: true, reason: '' });
      }
      if (pathname === '/api/title-style' && method === 'GET') {
        return json({ profiles: {}, bounds: {}, positions: ['top', 'middle', 'bottom'], base_size: {} });
      }
      if (pathname === '/api/twitch/info' && method === 'GET') {
        return json({ title: 'Mocked pilot VOD', duration: 600 });
      }
      if (pathname === '/api/jobs' && method === 'POST') {
        state.launchBody = request.postDataJSON();
        state.launchCount += 1;
        if (state.queueErrors.length) return json({ detail: state.queueErrors.shift() }, 503);
        return json({ job_id: jobId }, 202);
      }
      if (pathname === `/api/jobs/${jobId}` && method === 'GET') {
        state.statusReads += 1;
        const clip = {
          uid: 'pilot-clip.mp4', clip: 'pilot-clip.mp4', candidate_id: 'pilot-candidate',
          event_time: '0:10', duration_s: 15, title: 'Pilot clip',
          url: `/files/${jobId}/pilot-clip.mp4`, vertical_mode: 'off', files: {},
          run_id: jobId, restorable: false,
        };
        if (state.statusReads === 1) {
          return json({ status: 'running', progress: { stage: 'cutting', percent: 50 },
            log_lines: ['Mocked processing'], log_total: 1, clips: [], run_id: jobId });
        }
        if (state.statusReads <= 4) return route.abort('failed');
        if (state.statusReads === 5) {
          return json({ status: 'running', progress: { stage: 'cutting', percent: 75 },
            log_lines: [], log_total: 1, clips: [], run_id: jobId });
        }
        if (state.statusReads <= 9) {
          return json({ status: 'publishing', progress: { stage: 'cutting', percent: 100 },
            log_lines: [], log_total: 1, clips: [clip], run_id: jobId });
        }
        return json({ status: 'done', progress: { stage: 'done', percent: 100 },
          log_lines: [], log_total: 1, clips: [clip], run_id: jobId,
          plot_url: null, error: null, error_code: null, result: { status: 'ok' } });
      }
      if (pathname === `/api/runs/${jobId}` && method === 'GET') {
        if (!state.account) return json({ detail: 'Нужно войти' }, 401);
        return json({ runId: jobId, status: 'done' });
      }
      if (pathname === '/api/clips/rerender-title' && method === 'POST') {
        state.rerenderBody = request.postDataJSON();
        return json({ ok: true, title: state.rerenderBody.new_title,
          url: `/files/${jobId}/pilot-clip-v2.mp4`, version_id: 'v2',
          active_version: 'v2', restorable: true, versions: [], files: {} });
      }
      if (pathname.startsWith('/api/') && method === 'GET') return json({});
      return json({ detail: `Unhandled mock: ${method} ${pathname}` }, 501);
    });
    // Source video and GPU-created files are intentionally synthetic. The
    // smoke covers their UI wiring, not codec playback or server processing.
    await page.route('**/files/**', (route) => route.fulfill({
      status: 200, contentType: 'video/mp4', body: Buffer.alloc(0),
    }));

    const pageErrors = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));
    await page.addInitScript(() => {
      window.__jobFinishedCount = 0;
      window.addEventListener('peakclip:job-finished', () => { window.__jobFinishedCount += 1; });
    });

    await page.goto(`${base}/signup#invite=smoke-invite&email=pilot%40example.com`);
    const dialog = page.getByRole('dialog');
    const signup = dialog.locator('.auth__track > div:not([inert])');
    await dialog.getByRole('heading', { name: 'Свой аккаунт' }).waitFor();
    assert.equal(await signup.getByLabel('Почта').inputValue(), 'pilot@example.com');
    assert.equal(await signup.getByLabel('Код приглашения').inputValue(), 'smoke-invite');
    assert.equal(new URL(page.url()).hash, '', 'invite secret should be scrubbed from the address');
    await signup.getByLabel('Как к вам обращаться').fill('Pilot User');
    await signup.getByLabel('Пароль').fill('pilot smoke password');
    await signup.locator('input[type="checkbox"]').check();
    const signupResponse = page.waitForResponse((response) =>
      new URL(response.url()).pathname === '/api/auth/signup');
    await signup.getByRole('button', { name: 'Создать аккаунт' }).click();
    await signupResponse;
    await page.getByText('Подтвердите почту, чтобы нарезать клипы.').waitFor();
    assert.equal(state.signupBody?.invite_token, 'smoke-invite');
    assert.equal(state.signupBody?.terms, true);
    assert.equal(state.signupBody?.terms_version, 'pilot-terms-v1');

    // This URL represents the verification link delivered to the mock inbox.
    await page.goto(`${base}/verify-email?token=mock-verification-token`);
    const toClipper = page.getByRole('link', { name: 'Нарезать клип' });
    await toClipper.waitFor();
    await toClipper.click();
    await page.locator('#studio label.opt').filter({
      has: page.locator('input[name="platform"][value="twitch"]'),
    }).click();
    await page.locator('#url').fill('https://www.twitch.tv/videos/12345');
    await page.locator('#presets [data-preset="best"]').click();
    await page.locator('label').filter({
      has: page.locator('input[name="resolution"][value="720p"]'),
    }).click();
    await page.evaluate(() => window.setLanguage('pl'));
    for (const expected of [
      /Kolejka przetwarzania klipów jest pełna/,
      /Przetwarzanie klipów jest chwilowo niedostępne/,
    ]) {
      const rejected = page.waitForResponse((response) => response.url().endsWith('/api/jobs')
        && response.request().method() === 'POST', { timeout: 5_000 });
      await page.locator('#startBtn').click();
      assert.equal((await rejected).status(), 503);
      await page.locator('#startError').getByText(expected).waitFor();
    }
    await page.evaluate(() => window.setLanguage('ru'));
    const launch = page.waitForResponse((response) => response.url().endsWith('/api/jobs')
      && response.request().method() === 'POST', { timeout: 5_000 });
    await page.locator('#startBtn').click();
    try {
      await launch;
    } catch (error) {
      const startError = await page.locator('#startError').textContent();
      const banner = await page.locator('#banner').textContent();
      throw new Error(`Source launch not sent: ${error.message}; startError=${startError}; banner=${banner}; pageErrors=${pageErrors.join('; ')}`);
    }
    assert.equal(state.verificationBody?.token, 'mock-verification-token');
    assert.equal(state.launchBody?.url, 'https://www.twitch.tv/videos/12345');
    assert.equal(state.launchCount, 3);

    // React status panel (default since portion 4): the offline notice is a
    // status line in #status-section, the stage and percent are .stage-name/.stage-pct.
    await page.waitForFunction(() =>
      document.querySelector('#status-section')?.textContent.includes('Нет связи с сервером'),
    null, { timeout: 10_000 });
    assert.match(await page.locator('#status-section [role="status"]').first().textContent(),
      /Нет связи с сервером.*продолжается/,
      'three lost status reads should show a truthful offline notice');
    await page.waitForFunction(() => {
      const section = document.querySelector('#status-section');
      return !section?.textContent.includes('Нет связи с сервером')
        && section?.querySelector('.stage-pct')?.textContent === '75%';
    }, null, { timeout: 10_000 });

    await page.waitForFunction(() => document.querySelector('#status-section .stage-name')?.textContent
      === 'Публикую готовые клипы…', null, { timeout: 10_000 });
    await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '99%',
      null, { timeout: 10_000 });
    assert.equal(await page.locator('#status-section .stage-pct').textContent(), '99%',
      'publication should stay below 100% until terminal success');
    assert.equal(await page.locator('#status-section').getByRole('button', { name: 'Остановить' }).isVisible(), true,
      'cancellation should remain available while publishing');
    assert.equal(await page.evaluate(() => window.__jobFinishedCount), 0,
      'publication must not announce a finished run');
    await page.locator('#clipDeck .cliptile').first().waitFor({ timeout: 10_000 });

    // A reload during publication must resume polling from the server-owned
    // active job and reach the actual terminal response.
    await page.reload();
    await page.waitForFunction(() => document.querySelector('#status-section .stage-name')?.textContent
      === 'Публикую готовые клипы…', null, { timeout: 10_000 });
    assert.equal(await page.locator('#status-section').getByRole('button', { name: 'Остановить' }).isVisible(), true,
      'resumed publication should retain its cancel control');
    assert.equal(await page.evaluate(() => window.__jobFinishedCount), 0,
      'resuming publication must not announce completion early');
    await page.waitForFunction(() => document.querySelector('#status-section .stage-name')?.textContent === 'Готово',
      null, { timeout: 10_000 });
    assert.equal(await page.evaluate(() => window.__jobFinishedCount), 1,
      'the run should announce completion after the terminal response');

    const tile = page.locator('#clipDeck .cliptile').first();
    await tile.waitFor({ timeout: 10_000 });
    await tile.click();
    const clipCard = page.locator('#clipsList .clip').filter({ has: page.locator('.clip__title-input') }).first();
    await clipCard.waitFor({ timeout: 10_000 });
    assert.equal(await clipCard.locator('.clip__title-input').inputValue(), 'Pilot clip');
    await clipCard.locator('.clip__title-input').fill('Pilot smoke rerender');
    // The split download menu exposes rendering without downloading.
    await clipCard.locator('.clip__dl-more').click();
    const rerender = clipCard.locator('[data-dl-act="burn"]');
    await rerender.waitFor();
    const rendered = page.waitForResponse((response) =>
      response.url().endsWith('/api/clips/rerender-title')
      && response.request().method() === 'POST', { timeout: 5_000 });
    await rerender.click();
    assert.equal((await rendered).status(), 200);
    await page.waitForFunction(() => {
      const status = document.querySelector('.clip__title-status');
      return status?.classList.contains('is-success');
    }, null, { timeout: 10_000 });
    assert.equal(state.rerenderBody?.new_title, 'Pilot smoke rerender');
    assert.equal(state.rerenderBody?.clip_url, `/files/${jobId}/pilot-clip.mp4`);

    // Account deletion follows a terminal run so the server's active-job
    // guard does not block the confirmation path.
    await page.goto(`${base}/profile?tab=settings`);
    await page.getByRole('tab', { name: 'Настройки' }).click();
    await page.getByRole('button', { name: 'Удалить аккаунт' }).click();
    const deletePrompt = page.locator('form.secretprompt');
    await deletePrompt.getByLabel('Пароль').fill('pilot smoke password');
    const deletion = page.waitForResponse((response) =>
      response.url().endsWith('/api/auth/account/delete')
      && response.request().method() === 'POST', { timeout: 5_000 });
    await deletePrompt.getByRole('button', { name: 'Удалить навсегда' }).click();
    assert.equal((await deletion).status(), 204);
    assert.equal(state.deleteCount, 1);
    assert.equal(state.deleteBody?.password, 'pilot smoke password');
    await page.getByRole('heading', { name: 'Профиль открывается после входа' }).waitFor();
    const postDelete = await page.evaluate(async (runId) => {
      const [account, run] = await Promise.all([
        fetch('/api/auth/me'),
        fetch(`/api/runs/${encodeURIComponent(runId)}`),
      ]);
      return { account: account.status, run: run.status };
    }, jobId);
    assert.deepEqual(postDelete, { account: 401, run: 401 });
    assert.deepEqual(pageErrors, [], `uncaught browser errors: ${pageErrors.join('; ')}`);
  } finally {
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('verification link for another account does not unlock the active account', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  try {
    await waitForServer(`${base}/verify-email`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const activeAccount = {
      name: 'Account B', email: 'b@example.com', createdAt: '2026-10-12T10:00:00Z',
      fresh: true, role: 'user', plan: 'free', emailVerified: false,
      hasPassword: true, providers: [],
    };
    const verifyRequests = [];
    await page.route(isApi, async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.pathname === '/api/health') {
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify({ ok: true, auth: true, lab: false, google: false }) });
      }
      if (url.pathname === '/api/auth/me') {
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify(activeAccount) });
      }
      if (url.pathname === '/api/auth/email/verify' && request.method() === 'POST') {
        const body = request.postDataJSON();
        verifyRequests.push(body);
        if (body.token === 'expired-token') {
          return route.fulfill({ status: 400, contentType: 'application/json',
            body: JSON.stringify({ detail: 'token_expired' }) });
        }
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify({ email: 'a@example.com' }) });
      }
      return route.fulfill({ status: 200, contentType: 'application/json', body: '{}' });
    });

    await page.goto(`${base}/verify-email?token=account-a-token`);
    await page.getByRole('heading', { name: 'Адрес подтверждён' }).waitFor();
    assert.equal(await page.locator('.vmail__eyebrow').textContent(), 'a@example.com',
      'success must identify the email owned by the verification token');
    assert.equal(await page.getByText(
      'Этот адрес подтверждён. Войдите в аккаунт с этим адресом, чтобы продолжить.',
    ).count(), 1, 'mismatched account should be told to sign in to the verified address');
    assert.equal(await page.getByRole('link', { name: 'Нарезать клип' }).count(), 0,
      'a successful token for A must not unlock the active account B');
    assert.equal(await page.getByRole('link', { name: 'Войти' }).getAttribute('href'), '/login',
      'mismatch should offer account sign-in');
    assert.deepEqual(verifyRequests, [{ token: 'account-a-token' }]);
    assert.equal(activeAccount.emailVerified, false,
      'the current account remains unverified');

    activeAccount.emailVerified = true;
    await page.goto(`${base}/verify-email?token=expired-token`);
    await page.getByRole('heading', { name: 'Адрес уже подтверждён' }).waitFor();
    assert.equal(await page.getByText(
      'Ссылка устарела или уже использована. Адрес вошедшего в аккаунт b@example.com подтверждён — можно продолжить.',
    ).count(), 1, 'expired link copy should describe the current account, not claim token ownership');
    assert.equal(await page.getByRole('link', { name: 'Нарезать клип' }).count(), 1,
      'a verified current account can continue after opening an expired link');
    assert.deepEqual(verifyRequests, [
      { token: 'account-a-token' }, { token: 'expired-token' },
    ]);
  } finally {
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('footage upload completion follows the current card after clip reconciliation', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  let releaseUpload;
  let releaseReconcile;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const account = { id: 'upload-race-account', name: 'Upload Race', email: 'upload-race@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free', hasPassword: true, providers: [] };
    const jobId = 'upload-race-run';
    const uploadedItem = { id: 'own-upload', title: 'My uploaded footage', kind: 'own',
      category: 'own', media_type: 'video', duration: 60, ready: true, has_audio: true };
    let uploadStarted;
    const uploadRequestStarted = new Promise((resolve) => { uploadStarted = resolve; });
    const uploadResponseReleased = new Promise((resolve) => { releaseUpload = resolve; });
    const reconcileReleased = new Promise((resolve) => { releaseReconcile = resolve; });
    let polls = 0;
    let uploaded = false;
    let failNextUpload = false;
    const clip = (title, uid = 'upload-race-clip.mp4', candidateId = 'upload-race-candidate') => ({
      uid, clip: uid, candidate_id: candidateId, event_time: '0:10', duration_s: 15, title,
      url: `/files/${jobId}/wide.mp4`, vertical_url: `/files/${jobId}/vertical.mp4`,
      clean_vertical_url: `/files/${jobId}/clean-vertical.mp4`, vertical_mode: 'blur',
      files: {}, run_id: jobId, restorable: false });
    const json = (route, body, status = 200) => route.fulfill({ status,
      contentType: 'application/json', body: JSON.stringify(body) });

    await page.route(isApi, async (route) => {
      const request = route.request();
      const pathname = new URL(request.url()).pathname;
      if (!pathname.startsWith('/api/')) return route.continue();
      const method = request.method();
      if (pathname === '/api/health') return json(route, { ok: true, auth: true, lab: false,
        google: false, pilotPaused: false, asr: true, model: { available: true }, cv: true });
      if (pathname === '/api/auth/me') return json(route, account);
      if (pathname === '/api/account/quota') return json(route, { unlimited: false, remainingMinutes: 120,
        plan: { id: 'free', monthlyMinutes: 120 }, usedMinutes: 0, reservedMinutes: 0,
        resetsAt: '2026-11-01T00:00:00Z' });
      if (pathname === '/api/account/active-job' || pathname === '/api/jobs/active') return json(route, { job: null });
      if (pathname === '/api/model/status') return json(route, { available: true, reason: '' });
      if (pathname === '/api/title-style') return json(route, { profiles: {}, bounds: {},
        positions: ['top', 'middle', 'bottom'], base_size: {} });
      if (pathname === '/api/twitch/info') return json(route, { title: 'Upload race VOD', duration: 600 });
      if (pathname === '/api/jobs' && method === 'POST') return json(route, { job_id: jobId }, 202);
      if (pathname === `/api/jobs/${jobId}` && method === 'GET') {
        polls += 1;
        if (polls > 1) await reconcileReleased;
        return json(route, { status: 'running', progress: { stage: 'cutting', percent: 65 + polls },
          log_lines: [], log_total: 0, clips: polls === 1
            ? [clip('Clip version one')]
            : [clip('Clip version two'), clip('Another clip', 'another-clip.mp4', 'another-candidate')],
          run_id: jobId });
      }
      if (pathname === '/api/footage' && method === 'GET') {
        return json(route, { items: uploaded ? [uploadedItem] : [], links: false,
          upload_mb: 500, own_limit: 30, own_retention_days: 10 });
      }
      if (pathname === '/api/footage/upload' && method === 'POST') {
        if (failNextUpload) {
          failNextUpload = false;
          return route.abort('failed');
        }
        uploadStarted();
        await uploadResponseReleased;
        uploaded = true;
        return json(route, uploadedItem, 201);
      }
      return json(route, {});
    });
    await page.route('**/files/**', (route) => route.fulfill({
      status: 200, contentType: 'video/mp4', body: Buffer.alloc(0),
    }));

    await page.goto(`${base}/`);
    await page.locator('#studio label.opt').filter({
      has: page.locator('input[name="platform"][value="twitch"]'),
    }).click();
    await page.locator('#url').fill('https://www.twitch.tv/videos/12345');
    await page.locator('#presets [data-preset="best"]').click();
    await page.locator('label').filter({
      has: page.locator('input[name="resolution"][value="720p"]'),
    }).click();
    await page.locator('#startBtn').click();

    await page.locator('#clipDeck .cliptile').first().waitFor({ timeout: 10_000 });
    await page.locator('#clipDeck .cliptile').first().click();
    const clipCard = page.locator('#clipsList .clip').filter({ has: page.locator('.clip__title-input') }).first();
    await clipCard.waitFor({ timeout: 10_000 });
    await page.evaluate(() => { window.__uploadRaceOldCard = document.querySelector('#clipsList .clip'); });
    await clipCard.locator('.clip__tab[data-tab="footage"]').click();
    await clipCard.locator('.clip__foot-plus').click();
    await clipCard.locator('.clip__foot-file').setInputFiles({ name: 'my-footage.mp4',
      mimeType: 'video/mp4', buffer: Buffer.from('fake-video') });
    await uploadRequestStarted;

    releaseReconcile();
    await page.waitForFunction(() => window.__uploadRaceOldCard
      && !window.__uploadRaceOldCard.isConnected, null, { timeout: 10_000 });
    releaseUpload();
    const currentCard = page.locator('#clipsList .clip').filter({ has: page.locator('.clip__title-input') }).first();
    await page.waitForFunction(() => [...document.querySelectorAll('#clipsList .clip__foot-addstatus')]
      .some((status) => status.textContent.includes('Добавлено в библиотеку.')), null, { timeout: 10_000 });
    assert.match(await currentCard.locator('.clip__foot-addstatus').textContent(), /Добавлено в библиотеку\./);
    assert.equal(await currentCard.locator('.clip__foot-pick-name').textContent(), 'My uploaded footage',
      'upload should auto-select its item on the reconciled current card');

    failNextUpload = true;
    await currentCard.locator('.clip__foot-file').setInputFiles({ name: 'my-footage.mp4',
      mimeType: 'video/mp4', buffer: Buffer.from('fake-video') });
    const uncertainStatus = currentCard.locator('.clip__foot-addstatus');
    await page.waitForFunction(() => [...document.querySelectorAll('#clipsList .clip__foot-addstatus')]
      .some((status) => status.textContent.includes('Связь прервалась')), null, { timeout: 10_000 });
    assert.match(await uncertainStatus.textContent(), /файл мог уже добавиться.*Проверьте раздел «Своё».*безопасно выбрать тот же файл ещё раз/);
    assert.doesNotMatch(await uncertainStatus.textContent(), /Добавлено в библиотеку/,
      'network failure must not claim upload success');
  } finally {
    if (releaseReconcile) releaseReconcile();
    if (releaseUpload) releaseUpload();
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('expired session stops active-run polling and clears the signed-in UI', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const state = { authenticated: true, expireSession: false,
      statusReads: 0, status401Reads: 0, authReads: 0 };
    const account = {
      id: 'pilot-user-1', name: 'Pilot User', email: 'pilot@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free',
      hasPassword: true, providers: [],
    };
    const jobId = 'pilot-expiring-run';
    await page.route(isApi, async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const pathname = url.pathname;
      const method = request.method();
      const json = (body, status = 200) => route.fulfill({
        status, contentType: 'application/json', body: JSON.stringify(body),
      });
      if (!pathname.startsWith('/api/')) return route.continue();
      if (pathname === '/api/health') return json({ ok: true, auth: true, lab: false,
        google: false, pilotPaused: false, asr: true, model: { available: true }, cv: true });
      if (pathname === '/api/auth/me') {
        state.authReads += 1;
        return state.authenticated ? json(account) : json({ detail: 'Нужно войти' }, 401);
      }
      if (pathname === '/api/auth/legal') return json({ published: true,
        termsVersion: 'pilot-terms-v1', termsUrl: 'https://pilot.example/terms',
        privacyUrl: 'https://pilot.example/privacy' });
      if (pathname === '/api/account/quota') return json({ unlimited: false,
        plan: { id: 'free', monthlyMinutes: 120 }, remainingMinutes: 120,
        usedMinutes: 0, reservedMinutes: 0, resetsAt: '2026-11-01T00:00:00Z' });
      if (pathname === '/api/account/active-job') {
        if (state.expireSession) return json({ detail: 'Нужно войти' }, 401);
        return json({ job: { jobId, status: 'running', percent: 25,
          title: 'Expiring session run', queuedAt: '2026-10-13T08:00:00Z' } });
      }
      // The React form (default since portion 4) discovers the run here, in the
      // full job description; the account banner endpoint above stays compact.
      if (pathname === '/api/jobs/active') {
        if (state.expireSession) return json({ detail: 'Нужно войти' }, 401);
        return json({ job: { job_id: jobId, kind: 'run', parent_id: null, status: 'running',
          title: 'Expiring session run', queued_at: '2026-10-13T08:00:00Z',
          started_at: '2026-10-13T08:00:01Z', finished_at: null, params: {} } });
      }
      if (pathname === '/api/model/status') return json({ available: true, reason: '' });
      if (pathname === '/api/title-style') return json({ profiles: {}, bounds: {},
        positions: ['top', 'middle', 'bottom'], base_size: {} });
      if (pathname === `/api/jobs/${jobId}`) {
        state.statusReads += 1;
        if (state.expireSession) {
          state.status401Reads += 1;
          return json({ detail: 'Нужно войти' }, 401);
        }
        return json({ status: 'running', progress: { stage: 'cutting', percent: 25 },
          log_lines: [], log_total: 0, clips: [], run_id: jobId });
      }
      if (pathname.startsWith('/api/')) return json({});
      return json({ detail: `Unhandled mock: ${method} ${pathname}` }, 501);
    });

    await page.goto(base);
    await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '25%',
      null, { timeout: 10_000 });
    assert.ok(state.statusReads >= 1, 'the active run should be polled before expiry');
    await page.locator('.active-job-note').waitFor({ timeout: 5_000 });

    const readsBeforeExpiry = state.authReads;
    state.expireSession = true;
    state.authenticated = false;
    const statusExpiryDeadline = Date.now() + 5_000;
    while (state.status401Reads === 0 && Date.now() < statusExpiryDeadline) {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    assert.ok(state.status401Reads > 0, 'the active run status endpoint should return 401');
    const authRefreshDeadline = Date.now() + 10_000;
    while (state.authReads <= readsBeforeExpiry && Date.now() < authRefreshDeadline) {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    assert.ok(state.authReads > readsBeforeExpiry, 'the expired session should trigger an /auth/me refresh');
    const signedOut = await page.waitForFunction(() => document.querySelector('.acct__enter') !== null,
      null, { timeout: 10_000 }).then(() => true).catch(() => false);
    assert.ok(signedOut, `signed-out account control missing; account UI=${await page.locator('.acct').textContent().catch(() => '')}; header=${await page.locator('header').innerText().catch(() => '')}`);
    // The React status panel and its Stop button leave with the signed-out account.
    await page.waitForFunction(() => !document.querySelector('#status-section'), null, { timeout: 10_000 });
    await page.locator('.active-job-note').waitFor({ state: 'detached', timeout: 5_000 });
    assert.equal(await page.getByText('Нет связи с сервером').count(), 0,
      'session expiry must not be presented as a network outage');

    const readsAfterExpiry = state.statusReads;
    await page.waitForTimeout(2_600);
    assert.equal(state.statusReads, readsAfterExpiry, 'polling must stop after the session expires');
  } finally {
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('unverified invited user gets an email confirmation message for YouTube preview', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);
  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    let previewReads = 0;
    await page.route(isApi, async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.pathname === '/api/youtube/info') {
        previewReads += 1;
        return route.fulfill({ status: 403, contentType: 'application/json',
          body: JSON.stringify({ detail: 'email_not_verified' }) });
      }
      if (url.pathname === '/api/health') return route.fulfill({ status: 200,
        contentType: 'application/json', body: JSON.stringify({ ok: true, auth: true,
          lab: false, google: false, pilotPaused: false, asr: true,
          model: { available: true }, cv: true }) });
      if (url.pathname === '/api/auth/me') return route.fulfill({ status: 200,
        contentType: 'application/json', body: JSON.stringify({ id: 'pilot-user', name: 'Pilot',
          email: 'pilot@example.com', emailVerified: false, fresh: true, role: 'user',
          plan: 'free', hasPassword: true, providers: [] }) });
      return route.fulfill({ status: 200, contentType: 'application/json', body: '{}' });
    });
    await page.goto(base);
    await page.locator('#studio label.opt').filter({
      has: page.locator('input[name="platform"][value="youtube"]'),
    }).click();
    // The React form shows the mode inside the parameters card, not in #studio.
    await page.locator('label.opt').filter({
      has: page.locator('input[name="mode"][value="sequential"]'),
    }).click();
    await page.locator('#url').fill('https://www.youtube.com/watch?v=preview-lock');
    await page.getByText('Подтвердите адрес электронной почты, чтобы загрузить данные YouTube.').waitFor({ timeout: 5_000 });
    assert.ok(previewReads >= 1, 'the preview must attempt the guarded API');
    assert.doesNotMatch(await page.locator('#seqHint').textContent(), /вручную|manual/i,
      'the preview notice must not imply that manual start bypasses email verification');
  } finally {
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('profile history shows retry on load failure and signs out after a 401', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const state = { authenticated: true, runsMode: 'unavailable', authReads: 0, runReads: 0,
      cancelMode: 'failed', cancelReads: 0 };
    const activeRun = { runId: 'stop-retry-run', platform: 'youtube', title: 'Stop retry stream',
      startedAt: '2026-10-12T10:00:00Z', vodDurationSec: 3600, status: 'running',
      reranker: 'off', clips: [], live: { stage: 'scanning', percent: 10,
        queued: false, stale: false, expected: 3, moments: 0 } };
    const expiredRun = { runId: 'expired-media-run', platform: 'youtube',
      title: 'Expired media run', startedAt: '2026-10-12T10:00:00Z',
      vodDurationSec: 3600, elapsedSec: 40, status: 'done', reranker: 'off',
      expiresAt: '2026-10-13T10:00:00Z', clips: [{ key: 'expired-clip',
        title: 'Expired media clip', atSec: 20, durationSec: 15,
        vertical: 'off', resolution: '720p', clipIds: { horizontal: 'expired-file-id' },
        url: null, mainUrl: null, downloadUrl: null, thumb: null }] };
    const account = {
      id: 'pilot-user-profile', name: 'Pilot User', email: 'pilot@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free',
      hasPassword: true, providers: [],
    };
    await page.route(isApi, async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const pathname = url.pathname;
      const method = request.method();
      const json = (body, status = 200) => route.fulfill({
        status, contentType: 'application/json', body: JSON.stringify(body),
      });
      if (!pathname.startsWith('/api/')) return route.continue();
      if (pathname === '/api/health') return json({ ok: true, auth: true, lab: false,
        google: false, pilotPaused: false, asr: true, model: { available: true }, cv: true });
      if (pathname === '/api/auth/me') {
        state.authReads += 1;
        return state.authenticated ? json(account) : json({ detail: 'Нужно войти' }, 401);
      }
      if (pathname === '/api/auth/legal') return json({ published: true,
        termsVersion: 'pilot-terms-v1', termsUrl: 'https://pilot.example/terms',
        privacyUrl: 'https://pilot.example/privacy' });
      if (pathname === '/api/runs') {
        state.runReads += 1;
        if (state.runsMode === 'expired') return json({ detail: 'Нужно войти' }, 401);
        if (state.runsMode === 'unavailable') return route.abort('failed');
        if (state.runsMode === 'live') return json({ runs: [], total: 0, active: activeRun });
        if (state.runsMode === 'expired-clip') {
          return json({ runs: [expiredRun], total: 1, active: null });
        }
        return json({ runs: [], total: 0, active: null });
      }
      if (pathname === '/api/runs/active') return json({ run: activeRun });
      if (pathname === '/api/jobs/stop-retry-run/cancel' && method === 'POST') {
        state.cancelReads += 1;
        return state.cancelMode === 'failed' ? json({ detail: 'unavailable' }, 503)
          : json({ ok: true });
      }
      if (pathname === '/api/account/storage') return json({ outputBytes: 0, cacheBytes: 0, freeBytes: 0 });
      if (pathname === '/api/account/quota') return json({ unlimited: false, remainingMinutes: 120,
        plan: { id: 'free', monthlyMinutes: 120 }, usedMinutes: 0, reservedMinutes: 0,
        resetsAt: '2026-11-01T00:00:00Z' });
      if (pathname === '/api/account/active-job') return json({ job: null });
      if (pathname === '/api/jobs/active') return json({ job: null });
      return json({});
    });

    await page.goto(`${base}/profile`);
    await page.getByRole('alert').waitFor({ timeout: 10_000 });
    assert.match(await page.getByRole('alert').innerText(), /не удалось загрузить историю/i);
    assert.equal(await page.locator('.prof__empty').count(), 0,
      'an API error must not look like a genuinely empty history');

    state.runsMode = 'ok';
    await page.getByRole('button', { name: 'Попробовать снова' }).click();
    await page.getByText('Здесь появятся ваши клипы').waitFor({ timeout: 10_000 });
    assert.ok(state.runReads >= 2, 'retry must issue a fresh history request');

    state.runsMode = 'live';
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('peakclip:job-finished')));
    const stop = page.getByRole('button', { name: 'Остановить: Stop retry stream' });
    await stop.waitFor({ timeout: 10_000 });
    await stop.click();
    await page.getByRole('button', { name: /Точно остановить\?: Stop retry stream/ }).click();
    const stopError = page.getByRole('alert');
    await stopError.waitFor({ timeout: 10_000 });
    assert.match(await stopError.innerText(), /сервер недоступен/i,
      'a rejected cancel must be announced to assistive technology');
    assert.equal(await page.getByRole('button', { name: 'Остановить: Stop retry stream' }).count(), 1,
      'the active run remains stoppable after failure');
    assert.equal(state.cancelReads, 1);

    state.cancelMode = 'accepted';
    await page.getByRole('button', { name: 'Остановить: Stop retry stream' }).click();
    await page.getByRole('button', { name: /Точно остановить\?: Stop retry stream/ }).click();
    await page.getByRole('button', { name: 'Останавливаю...' }).waitFor({ timeout: 10_000 });
    assert.equal(await page.getByRole('alert').count(), 0,
      'a successful retry clears the prior error and only then shows stopping');
    assert.equal(state.cancelReads, 2);

    state.runsMode = 'expired-clip';
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('peakclip:job-finished')));
    await page.getByText('Expired media run').waitFor({ timeout: 10_000 });
    await page.getByRole('button', { name: 'Показать 1 клип' }).click();
    await page.getByText('Expired media clip').waitFor({ timeout: 10_000 });
    assert.equal(await page.locator('[data-clip-ref="expired-media-run:expired-clip"] .clipline__dlbtn').count(), 0,
      'an expired clip ID must not restore a download control after signed links disappear');
    assert.equal(await page.locator('[data-clip-ref="expired-media-run:expired-clip"] .clipline__editbtn').count(), 0,
      'an expired clip ID must not restore an editor control after signed links disappear');

    const readsBeforeExpiry = state.authReads;
    state.authenticated = false;
    state.runsMode = 'expired';
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('peakclip:job-finished')));
    await page.getByRole('heading', { name: 'Ваши клипы будут ждать вас здесь' }).waitFor({ timeout: 10_000 });
    await page.getByRole('link', { name: 'Войти' }).waitFor({ timeout: 10_000 });
    assert.ok(state.authReads > readsBeforeExpiry, 'a history 401 must refresh /auth/me');
    assert.equal(await page.getByRole('alert').count(), 0,
      'session expiry should switch to the guest view, not show a network error');
  } finally {
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('profile does not show a previous account history response after account switch', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const accountA = {
      id: 'pilot-account-a', name: 'Account A', email: 'a@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free',
      hasPassword: true, providers: [],
    };
    const accountB = { ...accountA, id: 'pilot-account-b', name: 'Account B', email: 'b@example.com' };
    const state = { account: accountA, runReads: 0, aRunsStarted: null };
    let releaseAResponse;
    let signalARunsStarted;
    state.aRunsStarted = new Promise((resolve) => { signalARunsStarted = resolve; });
    const aResponseReleased = new Promise((resolve) => { releaseAResponse = resolve; });
    const json = (route, body, status = 200) => route.fulfill({
      status, contentType: 'application/json', body: JSON.stringify(body),
    });
    const historyFor = (owner, title) => ({
      runs: [{ runId: `run-${owner}`, title, sourceUrl: '', platform: 'twitch',
        status: 'done', startedAt: '2026-10-12T10:00:00Z', vodDurationSec: 600,
        elapsedSec: 20, reranker: 'off', expiresAt: null, pinned: false,
        pinnedAt: null, clips: [], feedback: null }],
      total: 1,
      active: null,
    });

    await page.route(isApi, async (route) => {
      const request = route.request();
      const pathname = new URL(request.url()).pathname;
      const method = request.method();
      if (!pathname.startsWith('/api/')) return route.continue();
      if (pathname === '/api/health') return json(route, { ok: true, auth: true, lab: false,
        google: false, pilotPaused: false, asr: true, model: { available: true }, cv: true });
      if (pathname === '/api/auth/legal') return json(route, { published: true,
        termsVersion: 'pilot-terms-v1', termsUrl: 'https://pilot.example/terms',
        privacyUrl: 'https://pilot.example/privacy' });
      if (pathname === '/api/auth/me' && method === 'GET') {
        return state.account ? json(route, state.account) : json(route, { detail: 'Нужно войти' }, 401);
      }
      if (pathname === '/api/auth/logout' && method === 'POST') {
        state.account = null;
        return route.fulfill({ status: 204, body: '' });
      }
      if (pathname === '/api/auth/login' && method === 'POST') {
        const credentials = request.postDataJSON();
        assert.equal(credentials.email, accountB.email);
        state.account = accountB;
        return json(route, accountB);
      }
      if (pathname === '/api/runs' && method === 'GET') {
        state.runReads += 1;
        const owner = state.account?.id;
        if (owner === accountA.id) {
          signalARunsStarted();
          await aResponseReleased;
          return json(route, historyFor('a', 'Account A private history marker'));
        }
        return json(route, historyFor('b', 'Account B history marker'));
      }
      if (pathname === '/api/account/storage') return json(route, { outputBytes: 0, cacheBytes: 0, freeBytes: 0 });
      if (pathname === '/api/account/quota') return json(route, { unlimited: false,
        remainingMinutes: 120, plan: { id: 'free', monthlyMinutes: 120 }, usedMinutes: 0,
        reservedMinutes: 0, resetsAt: '2026-11-01T00:00:00Z' });
      if (pathname === '/api/account/active-job') return json(route, { job: null });
      if (pathname === '/api/jobs/active') return json(route, { job: null });
      return json(route, {});
    });

    await page.goto(`${base}/profile?tab=settings`);
    await page.getByRole('button', { name: 'Выйти' }).waitFor({ timeout: 10_000 });
    await state.aRunsStarted;

    await page.getByRole('button', { name: 'Выйти' }).click();
    await page.getByRole('heading', { name: 'Профиль открывается после входа' }).waitFor({ timeout: 10_000 });
    // Publish the same account event as successful login while keeping the
    // profile route mounted, so the old request can still finish on this page.
    state.account = accountB;
    await page.evaluate((nextAccount) => {
      window.dispatchEvent(new CustomEvent('peakclip:account',
        { detail: { account: nextAccount } }));
    }, accountB);
    await page.getByRole('tab', { name: 'История клипов' }).click();
    try {
      await page.getByText('Account B history marker').waitFor({ timeout: 10_000 });
    } catch (error) {
      throw new Error(`B history not visible: ${error.message}; reads=${state.runReads}; page=${(await page.locator('body').innerText()).slice(0, 1200)}`);
    }

    // Resolve account A's earlier response only after account B's history has
    // reached the page. The stale response must not replace B's visible data.
    releaseAResponse();
    await page.waitForTimeout(150);
    assert.equal(await page.getByText('Account A private history marker').count(), 0,
      'a late response from the signed-out account must not appear in the new account history');
    assert.equal(await page.getByText('Account B history marker').count(), 1,
      'the signed-in account history should remain visible');
    assert.ok(state.runReads >= 2, 'both account history requests should have been exercised');
  } finally {
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('profile ignores an older same-account history response', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  let releaseInitial;
  let releaseInitialStorage;
  let releaseInitialQuota;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const account = { id: 'same-account', name: 'Same Account', email: 'same@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free', hasPassword: true, providers: [] };
    let initialStarted;
    const initialRequestStarted = new Promise((resolve) => { initialStarted = resolve; });
    let reloadStarted;
    const reloadRequestStarted = new Promise((resolve) => { reloadStarted = resolve; });
    const initialResponseReleased = new Promise((resolve) => { releaseInitial = resolve; });
    let initialStorageStarted;
    const initialStorageRequestStarted = new Promise((resolve) => { initialStorageStarted = resolve; });
    let storageReloadStarted;
    const storageReloadRequestStarted = new Promise((resolve) => { storageReloadStarted = resolve; });
    const initialStorageResponseReleased = new Promise((resolve) => { releaseInitialStorage = resolve; });
    let bothInitialQuotaStarted;
    const bothInitialQuotaRequestsStarted = new Promise((resolve) => { bothInitialQuotaStarted = resolve; });
    let quotaReloadStarted;
    const quotaReloadRequestStarted = new Promise((resolve) => { quotaReloadStarted = resolve; });
    const initialQuotaResponseReleased = new Promise((resolve) => { releaseInitialQuota = resolve; });
    let runReads = 0;
    let storageReads = 0;
    let quotaReads = 0;
    const json = (route, body) => route.fulfill({ status: 200,
      contentType: 'application/json', body: JSON.stringify(body) });
    const history = (title) => ({
      runs: [{ runId: title, title, sourceUrl: '', platform: 'twitch', status: 'done',
        startedAt: '2026-10-12T10:00:00Z', vodDurationSec: 600, elapsedSec: 20,
        reranker: 'off', expiresAt: null, pinned: false, pinnedAt: null, clips: [], feedback: null }],
      total: 1,
      active: null,
    });
    await page.route(isApi, async (route) => {
      const pathname = new URL(route.request().url()).pathname;
      if (!pathname.startsWith('/api/')) return route.continue();
      if (pathname === '/api/health') return json(route, { ok: true, auth: true, lab: false,
        google: false, pilotPaused: false, asr: true, model: { available: true }, cv: true });
      if (pathname === '/api/auth/me') return json(route, account);
      if (pathname === '/api/runs') {
        runReads += 1;
        if (runReads === 1) {
          initialStarted();
          await initialResponseReleased;
          return json(route, history('Older history response'));
        }
        reloadStarted();
        return json(route, history('Newer history response'));
      }
      if (pathname === '/api/account/storage') {
        storageReads += 1;
        if (storageReads === 1) {
          initialStorageStarted();
          await initialStorageResponseReleased;
          return json(route, { outputBytes: 1_000_000_000, cacheBytes: 0, freeBytes: 0 });
        }
        storageReloadStarted();
        return json(route, { outputBytes: 500_000_000, cacheBytes: 0, freeBytes: 0 });
      }
      if (pathname === '/api/account/quota') {
        quotaReads += 1;
        if (quotaReads <= 2) {
          if (quotaReads === 2) bothInitialQuotaStarted();
          await initialQuotaResponseReleased;
          return json(route, { unlimited: false, remainingMinutes: 120,
            plan: { id: 'free', monthlyMinutes: 120 }, usedMinutes: 0, reservedMinutes: 0,
            resetsAt: '2026-11-01T00:00:00Z' });
        }
        quotaReloadStarted();
        return json(route, { unlimited: false, remainingMinutes: 30,
          plan: { id: 'free', monthlyMinutes: 120 }, usedMinutes: 90, reservedMinutes: 0,
          resetsAt: '2026-11-01T00:00:00Z' });
      }
      if (pathname === '/api/account/active-job' || pathname === '/api/jobs/active') return json(route, { job: null });
      return json(route, {});
    });

    await page.goto(`${base}/profile`);
    await initialRequestStarted;
    await Promise.all([initialStorageRequestStarted, bothInitialQuotaRequestsStarted]);

    // A second same-session quota response and a storage refresh after clearing
    // should win if the initial requests resolve late.
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('peakclip:devmode')));
    await quotaReloadRequestStarted;
    await page.locator('.prof__stats').getByText('30 мин').waitFor({ timeout: 10_000 });

    // This event uses the same history reload hook as a completed run/edit.
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('peakclip:job-finished')));
    await reloadRequestStarted;
    await page.getByText('Newer history response').waitFor({ timeout: 10_000 });

    // Let the earlier history response settle now that its stale-result guard
    // has been observed. Keep only the storage and quota requests pending for
    // the remaining state-ordering checks.
    releaseInitial();
    await page.waitForTimeout(100);
    assert.equal(await page.getByText('Older history response').count(), 0,
      'a late same-account response must not replace the newer history');
    assert.equal(await page.getByText('Newer history response').count(), 1,
      'the newest history response should remain visible');

    // Clear-history uses the real storage refresh path, so the old storage
    // request can now be released after its newer response has been rendered.
    await page.getByRole('button', { name: 'Очистить историю…' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Удалить всё' }).click();
    await storageReloadRequestStarted;
    await page.getByRole('tab', { name: 'Настройки' }).click();
    await page.locator('.storage__legend li').getByText(/готовые клипы: 500 МБ/).waitFor({ timeout: 10_000 });

    releaseInitialStorage();
    releaseInitialQuota();
    await page.waitForTimeout(150);
    assert.equal(await page.locator('.prof__stats').getByText('2 ч').count(), 0,
      'a late profile quota response must not replace the latest devmode-triggered quota');
    assert.equal(await page.locator('.storage__legend li').getByText(/готовые клипы: 500 МБ/).count(), 1,
      'a late pre-clear storage response must not restore the old used-space total');
    assert.ok(runReads >= 3, 'the test should exercise history refresh and clear-history refresh requests');
    assert.equal(storageReads, 2, 'the test should overlap exactly two storage requests');
    assert.ok(quotaReads >= 3, 'the test should overlap initial quota requests with a fresh response');
  } finally {
    if (releaseInitial) releaseInitial();
    if (releaseInitialStorage) releaseInitialStorage();
    if (releaseInitialQuota) releaseInitialQuota();
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('run form keeps the latest quota after switching accounts', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  let releaseOldQuota;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const accountA = { id: 'quota-a', name: 'Quota A', email: 'quota-a@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free', hasPassword: true, providers: [] };
    const accountB = { ...accountA, id: 'quota-b', name: 'Quota B', email: 'quota-b@example.com' };
    let quotaReads = 0;
    let oldQuotaStarted;
    let bothOldQuotasStarted;
    let freshQuotaStarted;
    const oldQuotaRequestStarted = new Promise((resolve) => { oldQuotaStarted = resolve; });
    const bothOldQuotaRequestsStarted = new Promise((resolve) => { bothOldQuotasStarted = resolve; });
    const freshQuotaRequestStarted = new Promise((resolve) => { freshQuotaStarted = resolve; });
    const oldQuotaResponseReleased = new Promise((resolve) => { releaseOldQuota = resolve; });
    const json = (route, body) => route.fulfill({ status: 200,
      contentType: 'application/json', body: JSON.stringify(body) });
    const quota = (maxClips, maxHeight) => ({ unlimited: false, remainingMinutes: 120,
      plan: { id: 'free', monthlyMinutes: 120, maxVodMinutes: 60, maxClips,
        maxHeight, retentionDays: 7 }, usedMinutes: 0, reservedMinutes: 0,
      resetsAt: '2026-11-01T00:00:00Z' });

    await page.route(isApi, async (route) => {
      const request = route.request();
      const pathname = new URL(request.url()).pathname;
      if (pathname === '/api/health') return json(route, { ok: true, auth: true, lab: false,
        google: false, pilotPaused: false, asr: true, model: { available: true }, cv: true });
      if (pathname === '/api/auth/me') return json(route, accountA);
      if (pathname === '/api/account/quota') {
        quotaReads += 1;
        if (quotaReads <= 2) {
          oldQuotaStarted();
          if (quotaReads === 2) bothOldQuotasStarted();
          await oldQuotaResponseReleased;
          return json(route, quota(2, 480));
        }
        freshQuotaStarted();
        return json(route, quota(9, 1080));
      }
      return json(route, {});
    });

    await page.goto(base);
    // React-форма (по умолчанию с порции 4) показывает параметры после выбора площадки.
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('#top').waitFor({ state: 'attached', timeout: 10_000 });
    await page.locator('#resOpts input[name="resolution"][value="1080p"]')
      .waitFor({ state: 'attached', timeout: 10_000 });
    await oldQuotaRequestStarted;
    await bothOldQuotaRequestsStarted;
    await page.evaluate((account) => window.dispatchEvent(new CustomEvent('peakclip:account', {
      detail: { account },
    })), accountB);
    await freshQuotaRequestStarted;
    await page.waitForFunction(() => document.querySelector('#top')?.max === '9',
      null, { timeout: 10_000 });
    const fullResolution = page.locator('#resOpts input[name="resolution"][value="1080p"]');
    assert.equal(await fullResolution.isDisabled(), false,
      'the replacement account should be able to select its allowed resolution');

    releaseOldQuota();
    await page.waitForTimeout(100);
    assert.equal(await page.locator('#top').getAttribute('max'), '9',
      'a late prior-account response must not replace the latest clip limit');
    assert.equal(await fullResolution.isDisabled(), false,
      'a late prior-account response must not relock the replacement account resolution');
  } finally {
    if (releaseOldQuota) releaseOldQuota();
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('history editor ignores a delayed previous-account run response after account switch', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  let releaseAResponse;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const accountA = { id: 'editor-account-a', name: 'Editor Account A', email: 'editor-a@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free', hasPassword: true, providers: [] };
    const accountB = { ...accountA, id: 'editor-account-b', name: 'Editor Account B', email: 'editor-b@example.com' };
    const state = { account: accountA };
    let signalARequest;
    const aRequestStarted = new Promise((resolve) => { signalARequest = resolve; });
    const aResponseReleased = new Promise((resolve) => { releaseAResponse = resolve; });
    const json = (route, body, status = 200) => route.fulfill({ status,
      contentType: 'application/json', body: JSON.stringify(body) });
    const historyFor = (owner, title) => ({
      runs: [{ runId: `editor-run-${owner}`, title: `Run ${owner}`, sourceUrl: 'https://twitch.tv/videos/1',
        platform: 'twitch', status: 'done', startedAt: '2026-10-12T10:00:00Z', vodDurationSec: 600,
        elapsedSec: 20, reranker: 'off', expiresAt: null, pinned: false, pinnedAt: null,
        clips: [{ key: `clip-${owner}`, favorite: false, candidateId: `candidate-${owner}`,
          atSec: 10, durationSec: 15, title, vertical: 'off', subtitleStyle: '', resolution: '720p',
          burnSubs: false, thumb: null, url: `/files/editor-run-${owner}/${owner}.mp4`,
          mainUrl: `/files/editor-run-${owner}/${owner}.mp4`, downloadUrl: `/files/editor-run-${owner}/${owner}.mp4`,
          clipIds: {} }]}],
      total: 1,
      active: null,
    });

    await page.route(isApi, async (route) => {
      const request = route.request();
      const pathname = new URL(request.url()).pathname;
      if (pathname === '/api/health') return json(route, { ok: true, auth: true, lab: false,
        google: false, pilotPaused: false, asr: true, model: { available: true }, cv: true });
      if (pathname === '/api/auth/legal') return json(route, { published: true,
        termsVersion: 'pilot-terms-v1', termsUrl: 'https://pilot.example/terms',
        privacyUrl: 'https://pilot.example/privacy' });
      if (pathname === '/api/auth/me') return state.account
        ? json(route, state.account) : json(route, { detail: 'Нужно войти' }, 401);
      if (pathname === '/api/runs') return json(route, state.account?.id === accountA.id
        ? historyFor('a', 'Account A history clip') : historyFor('b', 'Account B history clip'));
      if (pathname === '/api/account/storage') return json(route, { outputBytes: 0, cacheBytes: 0, freeBytes: 0 });
      if (pathname === '/api/account/quota') return json(route, { unlimited: false, remainingMinutes: 120,
        plan: { id: 'free', monthlyMinutes: 120 }, usedMinutes: 0, reservedMinutes: 0,
        resetsAt: '2026-11-01T00:00:00Z' });
      if (pathname === '/api/account/active-job' || pathname === '/api/jobs/active') return json(route, { job: null });
      if (pathname === '/api/title-style') return json(route, { profiles: {}, bounds: {},
        positions: ['top', 'middle', 'bottom'], base_size: {} });
      if (pathname === '/api/jobs/editor-run-a') {
        signalARequest();
        await aResponseReleased;
        return json(route, { status: 'done', progress: { stage: 'done', percent: 100 },
          log_lines: [], log_total: 0, run_id: 'editor-run-a', plot_url: null,
          clips: [{ uid: 'private-a.mp4', clip: 'private-a.mp4', candidate_id: 'candidate-a',
            event_time: '0:10', duration_s: 15, title: 'PRIVATE Account A editor response',
            url: '/files/editor-run-a/private-a.mp4', vertical_mode: 'off', files: {},
            run_id: 'editor-run-a', restorable: false }], result: { status: 'ok' } });
      }
      return json(route, {});
    });

    await page.goto(`${base}/profile`);
    await page.locator('.prof__cliptoggle').waitFor({ timeout: 10_000 });
    await page.locator('.prof__cliptoggle').click();
    await page.getByText('Account A history clip').waitFor({ timeout: 10_000 });
    await page.getByRole('button', { name: 'Редактировать' }).click();
    let requestTimeout;
    try {
      await Promise.race([aRequestStarted, new Promise((_, reject) => {
        requestTimeout = setTimeout(() => reject(new Error('history editor run request did not start')), 10_000);
      })]);
    } finally { clearTimeout(requestTimeout); }

    // Exercise the same account-change event published by useAccount, keeping
    // the browser document alive while the previous run request is pending.
    state.account = accountB;
    await page.evaluate((nextAccount) => {
      window.dispatchEvent(new CustomEvent('peakclip:account', { detail: { account: null } }));
      window.dispatchEvent(new CustomEvent('peakclip:account', { detail: { account: nextAccount } }));
    }, accountB);
    await page.locator('.prof__cliptoggle').waitFor({ timeout: 10_000 });
    await page.locator('.prof__cliptoggle').click();
    await page.getByText('Account B history clip').waitFor({ timeout: 10_000 });
    releaseAResponse();
    await page.waitForTimeout(150);
    assert.equal(await page.getByText('PRIVATE Account A editor response').count(), 0,
      'a delayed run from the signed-out account must not enter the new account editor');
    assert.equal(await page.locator('#clipStage').evaluate((dialog) => dialog.open), false,
      'the new account must not retain or open the previous account editor');
  } finally {
    if (releaseAResponse) releaseAResponse();
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('restore and version switching offer sign-in when the editor session expires', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const account = { id: 'editor-expiry-account', name: 'Editor Expiry',
      email: 'editor-expiry@example.com', emailVerified: true, fresh: false,
      role: 'user', plan: 'free', hasPassword: true, providers: [] };
    const state = { account, authReads: 0, unauthorizedAction: null,
      rateAction: null, lostAction: null, reconciliation401: false, activeVersion: 'v2' };
    const jobId = 'editor-expiry-run';
    const json = (route, body, status = 200) => route.fulfill({ status,
      contentType: 'application/json', body: JSON.stringify(body) });
    const history = {
      runs: [{ runId: jobId, title: 'Editor expiry run', sourceUrl: '', platform: 'twitch',
        status: 'done', startedAt: '2026-10-12T10:00:00Z', vodDurationSec: 600,
        elapsedSec: 20, reranker: 'off', expiresAt: null, pinned: false, pinnedAt: null,
        clips: [{ key: 'clip-expiry', favorite: false, candidateId: 'candidate-expiry',
          atSec: 10, durationSec: 15, title: 'Editor expiry clip', vertical: 'off',
          subtitleStyle: '', resolution: '720p', burnSubs: false, thumb: null,
          url: `/files/${jobId}/clip.mp4`, mainUrl: `/files/${jobId}/clip.mp4`,
          downloadUrl: `/files/${jobId}/clip.mp4`, clipIds: {} }] }],
      total: 1,
      active: null,
    };

    await page.route(isApi, async (route) => {
      const request = route.request();
      const pathname = new URL(request.url()).pathname;
      const method = request.method();
      if (pathname === '/api/health') return json(route, { ok: true, auth: true, lab: false,
        google: false, pilotPaused: false, asr: true, model: { available: true }, cv: true });
      if (pathname === '/api/auth/legal') return json(route, { published: true,
        termsVersion: 'pilot-terms-v1', termsUrl: 'https://pilot.example/terms',
        privacyUrl: 'https://pilot.example/privacy' });
      if (pathname === '/api/auth/me') {
        state.authReads += 1;
        return state.account ? json(route, state.account) : json(route, { detail: 'Нужно войти' }, 401);
      }
      if (pathname === '/api/runs') return json(route, history);
      if (pathname === '/api/account/storage') return json(route, { outputBytes: 0, cacheBytes: 0, freeBytes: 0 });
      if (pathname === '/api/account/quota') return json(route, { unlimited: false, remainingMinutes: 120,
        plan: { id: 'free', monthlyMinutes: 120 }, usedMinutes: 0,
        resetsAt: '2026-11-01T00:00:00Z' });
      if (pathname === '/api/account/active-job' || pathname === '/api/jobs/active') return json(route, { job: null });
      if (pathname === '/api/title-style') return json(route, { profiles: {}, bounds: {},
        positions: ['top', 'middle', 'bottom'], base_size: {} });
      if (pathname === `/api/jobs/${jobId}` && state.reconciliation401) {
        state.reconciliation401 = false;
        return json(route, { detail: 'Нужно войти' }, 401);
      }
      if (pathname === `/api/jobs/${jobId}`) return json(route, { status: 'done',
        progress: { stage: 'done', percent: 100 }, log_lines: [], log_total: 0,
        run_id: jobId, clips: [{ uid: 'clip-expiry.mp4', clip: 'clip-expiry.mp4',
          candidate_id: 'candidate-expiry', event_time: '0:10', duration_s: 15,
          title: 'Editor expiry clip', url: `/files/${jobId}/clip.mp4?v=${state.activeVersion}`,
          vertical_mode: 'off', files: {}, run_id: jobId, restorable: true,
          versions: [{ version_id: 'v1', kind: 'original', active: state.activeVersion === 'v1' },
            { version_id: 'v2', kind: 'burn', active: state.activeVersion === 'v2' }],
          active_version: state.activeVersion }] });
      if (pathname === '/api/clips/restore-title' && method === 'POST') {
        if (state.unauthorizedAction === 'restore') {
          state.unauthorizedAction = null;
          state.account = null;
          return json(route, { detail: 'Нужно войти' }, 401);
        }
        if (state.rateAction === 'restore') {
          state.rateAction = null;
          return json(route, { detail: 'Слишком часто. Подождите немного и повторите.' }, 429);
        }
        if (state.lostAction === 'restore') {
          state.lostAction = null;
          state.activeVersion = 'v1';
          return route.abort('failed');
        }
        return json(route, {});
      }
      if (pathname === '/api/clips/switch-version' && method === 'POST') {
        if (state.unauthorizedAction === 'switch') {
          state.unauthorizedAction = null;
          state.account = null;
          return json(route, { detail: 'Нужно войти' }, 401);
        }
        if (state.rateAction === 'switch') {
          state.rateAction = null;
          return json(route, { detail: 'Слишком часто. Подождите немного и повторите.' }, 429);
        }
        if (state.lostAction === 'switch') {
          state.lostAction = null;
          state.activeVersion = JSON.parse(request.postData()).version_id;
          return route.abort('failed');
        }
        return json(route, {});
      }
      return json(route, {});
    });
    await page.route('**/files/**', (route) => route.fulfill({
      status: 200, contentType: 'video/mp4', body: Buffer.alloc(0),
    }));

    async function openEditor() {
      await page.goto(`${base}/profile`);
      await page.locator('.prof__cliptoggle').waitFor({ timeout: 10_000 });
      await page.locator('.prof__cliptoggle').click();
      await page.getByText('Editor expiry clip').first().waitFor({ timeout: 10_000 });
      await page.getByRole('button', { name: 'Редактировать' }).click();
      await page.locator('#clipStage[open]').waitFor({ timeout: 10_000 });
    }

    async function expectSessionGate(action) {
      const authReads = state.authReads;
      await action();
      await page.locator('.auth--sheet').getByRole('heading', {
        name: 'Войдите, чтобы нарезать клипы',
      }).waitFor({ timeout: 10_000 });
      const deadline = Date.now() + 10_000;
      while (state.authReads <= authReads && Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 25));
      }
      assert.ok(state.authReads > authReads, '401 should refresh /api/auth/me');
    }

    await openEditor();
    state.unauthorizedAction = 'restore';
    const restore = page.locator('#clipStage .clip__restore');
    await expectSessionGate(async () => {
      await restore.click();
      await restore.click();
    });

    state.account = account;
    await openEditor();
    state.unauthorizedAction = 'switch';
    await expectSessionGate(() => page.locator('#clipStage .clip__ver[data-version-id="v1"]').click());

    state.account = account;
    await openEditor();
    state.rateAction = 'restore';
    const restoreRate = page.locator('#clipStage .clip__restore');
    await restoreRate.click();
    await restoreRate.click();
    const restoreStatus = page.locator('#clipStage .clip__title-status.is-error');
    await restoreStatus.waitFor({ timeout: 10_000 });
    assert.match(await restoreStatus.textContent(), /Слишком часто — попробуйте через несколько минут\./);

    state.rateAction = 'switch';
    await page.locator('#clipStage .clip__ver[data-version-id="v1"]').click();
    const switchStatus = page.locator('#clipStage .clip__vers-status.is-error');
    await switchStatus.waitFor({ timeout: 10_000 });
    assert.match(await switchStatus.textContent(), /Слишком часто — попробуйте через несколько минут\./);

    state.lostAction = 'switch';
    await page.locator('#clipStage .clip__ver[data-version-id="v1"]').click();
    await page.locator('#clipStage .clip__vers-status.is-success').waitFor({ timeout: 10_000 });
    assert.equal(state.activeVersion, 'v1');
    assert.ok(await page.locator('#clipStage .clip__ver[data-version-id="v1"]').evaluate(
      (pill) => pill.classList.contains('is-active')));
    assert.match(await page.locator('#clipStage .clip__player').getAttribute('src'), /v=v1/);

    state.activeVersion = 'v2';
    await openEditor();
    state.lostAction = 'restore';
    const lostRestore = page.locator('#clipStage .clip__restore');
    await lostRestore.click();
    await lostRestore.click();
    await page.locator('#clipStage .clip__title-status.is-success').waitFor({ timeout: 10_000 });
    assert.equal(state.activeVersion, 'v1');
    assert.ok(await page.locator('#clipStage .clip__ver[data-version-id="v1"]').evaluate(
      (pill) => pill.classList.contains('is-active')));
    assert.match(await page.locator('#clipStage .clip__player').getAttribute('src'), /v=v1/);

    state.lostAction = 'switch';
    state.reconciliation401 = true;
    await expectSessionGate(() => page.locator('#clipStage .clip__ver[data-version-id="v2"]').click());
    assert.doesNotMatch(await page.locator('#clipStage .clip__vers-status').textContent(),
      /Не удалось проверить результат/);
    assert.doesNotMatch(await page.locator('#clipStage .clip__vers-status').getAttribute('class'),
      /is-busy/);

    state.activeVersion = 'v2';
    await openEditor();
    state.lostAction = 'restore';
    state.reconciliation401 = true;
    await expectSessionGate(async () => {
      const restoreAfterExpiry = page.locator('#clipStage .clip__restore');
      await restoreAfterExpiry.click();
      await restoreAfterExpiry.click();
    });
    assert.doesNotMatch(await page.locator('#clipStage .clip__title-status').textContent(),
      /Не удалось проверить результат/);
    assert.doesNotMatch(await page.locator('#clipStage .clip__title-status').getAttribute('class'),
      /is-busy/);
  } finally {
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('landing page clears completed clips when the account changes', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const accountA = { id: 'account-a', name: 'Account A', email: 'a@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free', hasPassword: true, providers: [] };
    const accountB = { ...accountA, id: 'account-b', name: 'Account B', email: 'b@example.com' };
    const state = { account: accountA };
    const json = (route, body, status = 200) => route.fulfill({ status,
      contentType: 'application/json', body: JSON.stringify(body) });
    await page.route(isApi, async (route) => {
      const request = route.request();
      const pathname = new URL(request.url()).pathname;
      if (pathname === '/api/health') return json(route, { ok: true, auth: true,
        lab: false, google: false, pilotPaused: false, asr: true,
        model: { available: true }, cv: true });
      if (pathname === '/api/auth/legal') return json(route, { published: true,
        termsVersion: 'pilot-terms-v1', termsUrl: 'https://pilot.example/terms',
        privacyUrl: 'https://pilot.example/privacy' });
      if (pathname === '/api/auth/me') return state.account
        ? json(route, state.account) : json(route, { detail: 'Нужно войти' }, 401);
      if (pathname === '/api/account/quota') return json(route, { unlimited: false,
        plan: { id: 'free', monthlyMinutes: 120 }, remainingMinutes: 120,
        usedMinutes: 0, reservedMinutes: 0, resetsAt: '2026-11-01T00:00:00Z' });
      if (pathname === '/api/account/active-job' || pathname === '/api/jobs/active') {
        return json(route, { job: null });
      }
      if (pathname === '/api/model/status') return json(route, { available: true, reason: '' });
      if (pathname === '/api/title-style') return json(route, { profiles: {}, bounds: {},
        positions: ['top', 'middle', 'bottom'], base_size: {} });
      if (pathname === '/api/twitch/info') return json(route, { title: 'Mock VOD', duration: 600 });
      if (pathname === '/api/jobs' && request.method() === 'POST') {
        return json(route, { job_id: 'account-a-run' }, 202);
      }
      if (pathname === '/api/jobs/account-a-run') return json(route, {
        status: 'done', progress: { stage: 'done', percent: 100 }, log_lines: [],
        log_total: 0, clips: [{ uid: 'account-a-clip.mp4', clip: 'account-a-clip.mp4',
          candidate_id: 'account-a-candidate', event_time: '0:10', duration_s: 15,
          title: 'Account A private clip', url: '/files/account-a-run/account-a-clip.mp4',
          vertical_mode: 'off', files: {}, run_id: 'account-a-run', restorable: false }],
        run_id: 'account-a-run', plot_url: '/files/account-a-run/account-a-plot.png', error: null, error_code: null,
        result: { status: 'ok' },
      });
      return json(route, {});
    });

    await page.goto(`${base}/#run`);
    // The React form is the default since portion 4; it has no window.startJob.
    await page.locator('#react-run-shell').waitFor();
    await page.locator('#studio label.opt').filter({
      has: page.locator('input[name="platform"][value="twitch"]'),
    }).click();
    assert.equal(await page.locator('#studio input[name="platform"][value="twitch"]').isChecked(), true);
    await page.locator('#url').fill('https://www.twitch.tv/videos/12345');
    await page.locator('#presets [data-preset="best"]').click();
    await page.locator('label').filter({
      has: page.locator('input[name="resolution"][value="720p"]'),
    }).click();
    await page.locator('#startBtn').click();
    await page.locator('#clipDeck .cliptile').waitFor({ timeout: 10_000 });
    assert.equal(await page.locator('#plotImg').getAttribute('src'), '/files/account-a-run/account-a-plot.png');
    await page.locator('#clipDeck .cliptile').first().click();
    await page.locator('#clipStage').waitFor({ state: 'visible' });

    // These are the account events published by useAccount after sign-out and sign-in.
    await page.evaluate((nextAccount) => {
      window.dispatchEvent(new CustomEvent('peakclip:account', { detail: { account: null } }));
      window.dispatchEvent(new CustomEvent('peakclip:account', { detail: { account: nextAccount } }));
    }, accountB);
    await page.waitForTimeout(100);
    assert.equal(await page.locator('#clipDeck .cliptile').count(), 0,
      'the new account must not see clips from the account that signed out');
    assert.equal(await page.locator('#plotImg').getAttribute('src'), null,
      'the new account must not retain the previous account plot');
    assert.equal(await page.locator('#clipStage').evaluate((dialog) => dialog.open), false,
      'the new account must not retain the previous account clip editor');
  } finally {
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('landing ignores a completed run response from a previous account', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND, stdio: 'ignore', windowsHide: true,
  });
  let browser;
  let releaseOldResponse = () => {};
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const accountA = { id: 'resume-account-a', name: 'Account A', email: 'resume-a@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free', hasPassword: true, providers: [] };
    const accountB = { ...accountA, id: 'resume-account-b', name: 'Account B', email: 'resume-b@example.com' };
    const oldJobId = 'resume-account-a-run';
    const state = { account: accountA };
    let signalOldRequest;
    const oldRequestStarted = new Promise((resolve) => { signalOldRequest = resolve; });
    const oldResponseReleased = new Promise((resolve) => { releaseOldResponse = resolve; });
    const json = (route, body, status = 200) => route.fulfill({
      status, contentType: 'application/json', body: JSON.stringify(body),
    });
    await page.addInitScript(({ email, jobId }) => {
      let hash = 5381;
      for (const ch of email) hash = ((hash * 33) ^ ch.codePointAt(0)) >>> 0;
      localStorage.setItem('peakclip:watchRun', JSON.stringify({ job: jobId, owner: hash.toString(36) }));
    }, { email: accountA.email, jobId: oldJobId });
    await page.route(isApi, async (route) => {
      const pathname = new URL(route.request().url()).pathname;
      if (pathname === '/api/health') return json(route, { ok: true, auth: true,
        lab: false, google: false, pilotPaused: false, asr: true,
        model: { available: true }, cv: true });
      if (pathname === '/api/auth/legal') return json(route, { published: true,
        termsVersion: 'pilot-terms-v1', termsUrl: 'https://pilot.example/terms',
        privacyUrl: 'https://pilot.example/privacy' });
      if (pathname === '/api/auth/me') return state.account
        ? json(route, state.account) : json(route, { detail: 'Нужно войти' }, 401);
      if (pathname === '/api/account/quota') return json(route, { unlimited: false,
        plan: { id: 'free', monthlyMinutes: 120 }, remainingMinutes: 120,
        usedMinutes: 0, reservedMinutes: 0, resetsAt: '2026-11-01T00:00:00Z' });
      if (pathname === '/api/jobs/active' || pathname === '/api/account/active-job') {
        return json(route, { job: null });
      }
      if (pathname === '/api/model/status') return json(route, { available: true, reason: '' });
      if (pathname === `/api/jobs/${oldJobId}`) {
        signalOldRequest();
        await oldResponseReleased;
        return json(route, { status: 'done', progress: { stage: 'done', percent: 100 },
          log_lines: [], log_total: 0, run_id: oldJobId, plot_url: null,
          clips: [{ uid: 'private-a.mp4', clip: 'private-a.mp4',
            candidate_id: 'private-a', event_time: '0:10', duration_s: 15,
            title: 'Private Account A result', url: `/files/${oldJobId}/private-a.mp4`,
            vertical_mode: 'off', files: {}, run_id: oldJobId, restorable: false }],
          result: { status: 'ok' }, error: null });
      }
      return json(route, {});
    });

    await page.goto(`${base}/#run`);
    let requestTimeout;
    try {
      await Promise.race([oldRequestStarted, new Promise((_, reject) => {
        requestTimeout = setTimeout(() => reject(new Error('old run request did not start')), 10_000);
      })]);
    } finally { clearTimeout(requestTimeout); }
    state.account = accountB;
    await page.evaluate((nextAccount) => {
      window.dispatchEvent(new CustomEvent('peakclip:account', { detail: { account: null } }));
      window.dispatchEvent(new CustomEvent('peakclip:account', { detail: { account: nextAccount } }));
    }, accountB);
    releaseOldResponse();
    await page.waitForTimeout(200);
    assert.equal(await page.locator('#clipDeck .cliptile').count(), 0,
      'a late result from the signed-out account must not render under the new account');
    assert.equal(await page.getByText('Private Account A result').count(), 0);
  } finally {
    releaseOldResponse();
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('header does not show another account active run after a delayed response', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND,
    stdio: 'ignore',
    windowsHide: true,
  });
  let browser;
  let releaseAResponse;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const accountA = { id: 'run-account-a', name: 'Run Account A', email: 'run-a@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free', hasPassword: true, providers: [] };
    const accountB = { ...accountA, id: 'run-account-b', name: 'Run Account B', email: 'run-b@example.com' };
    const state = { account: accountA, activeReads: 0 };
    let signalARead;
    const aResponseReleased = new Promise((resolve) => { releaseAResponse = resolve; });
    const aReadStarted = new Promise((resolve) => { signalARead = resolve; });
    const json = (route, body, status = 200) => route.fulfill({ status,
      contentType: 'application/json', body: JSON.stringify(body) });
    await page.route(isApi, async (route) => {
      const pathname = new URL(route.request().url()).pathname;
      if (pathname === '/api/health') return json(route, { ok: true, auth: true,
        lab: false, google: false, pilotPaused: false, asr: true,
        model: { available: true }, cv: true });
      if (pathname === '/api/auth/legal') return json(route, { published: true,
        termsVersion: 'pilot-terms-v1', termsUrl: 'https://pilot.example/terms',
        privacyUrl: 'https://pilot.example/privacy' });
      if (pathname === '/api/auth/me') return state.account
        ? json(route, state.account) : json(route, { detail: 'Нужно войти' }, 401);
      if (pathname === '/api/account/quota') return json(route, { unlimited: false,
        plan: { id: 'free', monthlyMinutes: 120 }, remainingMinutes: 120,
        usedMinutes: 0, reservedMinutes: 0, resetsAt: '2026-11-01T00:00:00Z' });
      if (pathname === '/api/jobs/active') {
        state.activeReads += 1;
        const owner = state.account?.id;
        if (owner === accountA.id) {
          signalARead();
          await aResponseReleased;
          return json(route, { job: { job_id: 'account-a-private-run', status: 'running' } });
        }
        return json(route, { job: null });
      }
      return json(route, {});
    });

    await page.goto(`${base}/profile`);
    await page.getByRole('button', { name: /Run Account A/ }).waitFor({ timeout: 10_000 });
    assert.notEqual(await Promise.race([aReadStarted.then(() => 'started'),
      new Promise((resolve) => setTimeout(() => resolve('timeout'), 2_000))]), 'timeout',
    `account A active-run request never started (reads: ${state.activeReads})`);
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('peakclip:account',
      { detail: { account: null } })));
    await page.getByRole('button', { name: 'Войти' }).waitFor({ timeout: 10_000 });
    state.account = accountB;
    await page.evaluate((account) => window.dispatchEvent(new CustomEvent('peakclip:account',
      { detail: { account } })), accountB);
    await page.getByRole('button', { name: /Run Account B/ }).waitFor({ timeout: 10_000 });

    // Let B's fresh check complete, then deliver A's old response.
    await page.waitForTimeout(100);
    releaseAResponse();
    await page.waitForTimeout(100);
    assert.equal(await page.getByRole('button', { name: /Run Account B.*Идёт нарезка/ }).count(), 0,
      'the header must not show A\'s active-run state for B');
    assert.ok(state.activeReads >= 2,
      'B should make a fresh active-run check instead of reusing A\'s request');
  } finally {
    releaseAResponse?.();
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('retry restore resumes for the new account after a delayed previous-account check', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND, stdio: 'ignore', windowsHide: true,
  });
  let browser;
  let releaseAResponse;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const accountA = { id: 'retry-account-a', name: 'Retry A', email: 'retry-a@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free', hasPassword: true, providers: [] };
    const accountB = { ...accountA, id: 'retry-account-b', name: 'Retry B', email: 'retry-b@example.com' };
    const state = { account: accountA, activeReadsA: 0, activeReadsB: 0, retryReads: 0 };
    let signalARead;
    const aReadStarted = new Promise((resolve) => { signalARead = resolve; });
    const aResponseReleased = new Promise((resolve) => { releaseAResponse = resolve; });
    const json = (route, body, status = 200) => route.fulfill({ status,
      contentType: 'application/json', body: JSON.stringify(body) });
    await page.route(isApi, async (route) => {
      const request = route.request();
      const pathname = new URL(request.url()).pathname;
      if (pathname === '/api/health') return json(route, { ok: true, auth: true,
        lab: false, google: false, pilotPaused: false, asr: true, model: { available: true }, cv: true });
      if (pathname === '/api/auth/legal') return json(route, { published: true,
        termsVersion: 'pilot-terms-v1', termsUrl: 'https://pilot.example/terms',
        privacyUrl: 'https://pilot.example/privacy' });
      if (pathname === '/api/auth/me') return json(route, state.account);
      if (pathname === '/api/account/quota') return json(route, { unlimited: false, remainingMinutes: 120,
        plan: { id: 'free', monthlyMinutes: 120 }, usedMinutes: 0, reservedMinutes: 0,
        resetsAt: '2026-11-01T00:00:00Z' });
      // The React form (default since portion 4) checks /api/jobs/active.
      if (pathname === '/api/account/active-job' || pathname === '/api/jobs/active') {
        if (state.account.id === accountA.id) {
          state.activeReadsA += 1;
          signalARead();
          await aResponseReleased;
        } else state.activeReadsB += 1;
        return json(route, { job: null });
      }
      if (pathname === '/api/jobs/retry-account-run') {
        state.retryReads += 1;
        return json(route, { status: 'error', job: { retry_params: {
          url: 'https://www.twitch.tv/videos/123', platform: 'twitch',
        } } });
      }
      return json(route, {});
    });

    await page.goto(`${base}/?retryRun=retry-account-run`);
    await aReadStarted;
    state.account = accountB;
    await page.evaluate((account) => window.dispatchEvent(new CustomEvent('peakclip:account',
      { detail: { account: null } })), accountB);
    await page.evaluate((account) => window.dispatchEvent(new CustomEvent('peakclip:account',
      { detail: { account } })), accountB);
    releaseAResponse();
    await page.getByText('Настройки восстановлены. Проверьте их и нажмите «Запустить».').waitFor({ timeout: 10_000 });
    assert.ok(state.activeReadsB >= 1, 'account B should make its own active-job check');
    assert.equal(state.retryReads, 1, 'account B should resume the retry restore that was coalesced while A was pending');
  } finally {
    releaseAResponse?.();
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('retry restore accepts Kick runs', async (t) => {
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND, stdio: 'ignore', windowsHide: true,
  });
  let browser;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const account = { id: 'retry-kick-account', name: 'Kick user', email: 'kick@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free', hasPassword: true, providers: [] };
    const json = (route, body, status = 200) => route.fulfill({ status,
      contentType: 'application/json', body: JSON.stringify(body) });
    await page.route(isApi, async (route) => {
      const pathname = new URL(route.request().url()).pathname;
      if (pathname === '/api/health') return json(route, { ok: true, auth: true,
        lab: false, google: false, pilotPaused: false, asr: true,
        model: { available: true }, cv: true });
      if (pathname === '/api/auth/legal') return json(route, { published: true,
        termsVersion: 'pilot-terms-v1', termsUrl: 'https://pilot.example/terms',
        privacyUrl: 'https://pilot.example/privacy' });
      if (pathname === '/api/auth/me') return json(route, account);
      if (pathname === '/api/account/quota') return json(route, { unlimited: false, remainingMinutes: 120,
        plan: { id: 'free', monthlyMinutes: 120 }, usedMinutes: 0, reservedMinutes: 0,
        resetsAt: '2026-11-01T00:00:00Z' });
      if (pathname === '/api/account/active-job') return json(route, { job: null });
      if (pathname === '/api/jobs/retry-kick-run') return json(route, { status: 'error', job: {
        retry_params: { url: 'https://kick.com/example/videos/123', platform: 'kick',
          mode: 'highlights', top: 3, candidate_count: 12 },
      } });
      return json(route, {});
    });

    await page.goto(`${base}/?retryRun=retry-kick-run#run`);
    await page.getByText('Настройки восстановлены. Проверьте их и нажмите «Запустить».')
      .waitFor({ timeout: 10_000 });
    assert.equal(await page.locator('input[name="platform"][value="kick"]').isChecked(), true);
    assert.equal(await page.locator('#url').inputValue(), 'https://kick.com/example/videos/123');
    assert.equal(new URL(page.url()).searchParams.has('retryRun'), false,
      'successful restoration should clear the retry marker');
  } finally {
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});

test('an open paused pilot page recovers when the operator resumes the pilot', async (t) => {
  // React form (default since portion 4): its health notice is #healthBanner;
  // #banner stays with the old results code (partial-run notice).
  const playwright = playwrightModule();
  if (!playwright) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') {
      throw new Error('Playwright is required for the CI browser smoke test');
    }
    t.skip('Install Playwright and set PEAKCLIP_PLAYWRIGHT_PATH if it is not on Node module paths');
    return;
  }
  assert.ok(fs.existsSync(VITE), `Vite entrypoint missing: ${VITE}`);

  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND, stdio: 'ignore', windowsHide: true,
  });
  let browser;
  try {
    await waitForServer(`${base}/`, vite);
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage();
    const account = { id: 'pause-account', name: 'Pilot User', email: 'pause@example.com',
      emailVerified: true, fresh: false, role: 'user', plan: 'free', hasPassword: true, providers: [] };
    const state = { pilotPaused: true, healthOk: true, healthMode: 'valid', healthReads: 0,
      launchCount: 0, activeJob: false, activeReads: 0, jobReads: 0 };
    const json = (route, body, status = 200) => route.fulfill({ status,
      contentType: 'application/json', body: JSON.stringify(body) });
    await page.route(isApi, async (route) => {
      const request = route.request();
      const pathname = new URL(request.url()).pathname;
      if (pathname === '/api/health') {
        state.healthReads += 1;
        if (state.healthMode === 'network') return route.abort('failed');
        if (state.healthMode === 'invalid') {
          return json(route, { ok: true, auth: true, lab: false, google: false });
        }
        return json(route, { ok: state.healthOk, auth: true, lab: false, google: false,
          pilotPaused: state.pilotPaused, asr: true, model: { available: true }, cv: true });
      }
      if (pathname === '/api/auth/legal') return json(route, { published: true,
        termsVersion: 'pilot-terms-v1', termsUrl: 'https://pilot.example/terms',
        privacyUrl: 'https://pilot.example/privacy' });
      if (pathname === '/api/auth/me') return json(route, account);
      if (pathname === '/api/account/quota') return json(route, { unlimited: false,
        plan: { id: 'free', monthlyMinutes: 120, maxVodMinutes: 60, maxClips: 3, maxHeight: 720 },
        remainingMinutes: 120, usedMinutes: 0, reservedMinutes: 0,
        resetsAt: '2026-11-01T00:00:00Z' });
      if (pathname === '/api/account/active-job' || pathname === '/api/jobs/active') {
        state.activeReads += 1;
        // Each endpoint answers in its own shape: the account banner's compact
        // job and the run form's full description (job_id) from /api/jobs/active.
        const job = pathname === '/api/jobs/active'
          ? { job_id: 'finished-pilot-job', kind: 'run', parent_id: null, status: 'running', title: '',
            queued_at: '2026-10-29T10:00:00Z', started_at: '2026-10-29T10:00:01Z', finished_at: null, params: {} }
          : { jobId: 'finished-pilot-job', status: 'running', percent: 90 };
        return json(route, { job: state.activeJob ? job : null });
      }
      if (pathname === '/api/jobs/finished-pilot-job') {
        state.jobReads += 1;
        return json(route, { status: 'done', progress: { stage: 'done', percent: 100 },
          job: { job_id: 'finished-pilot-job', params: {} }, clips: [], log_lines: [] });
      }
      if (pathname === '/api/model/status') return json(route, { available: true, reason: '' });
      if (pathname === '/api/title-style') return json(route, { profiles: {}, bounds: {},
        positions: ['top', 'middle', 'bottom'], base_size: {} });
      if (pathname === '/api/jobs' && request.method() === 'POST') {
        state.launchCount += 1;
        return json(route, { job_id: 'resumed-pilot-job' }, 202);
      }
      return json(route, {});
    });

    await page.goto(`${base}/#run`);
    await page.getByText('Новые задачи временно приостановлены. Готовые клипы и история доступны.')
      .first().waitFor({ timeout: 10_000 });
    await page.locator('#studio label.opt').filter({
      has: page.locator('input[name="platform"][value="twitch"]'),
    }).click();
    assert.equal(await page.locator('#startBtn').isDisabled(), true);
    const initialHealthReads = state.healthReads;
    assert.ok(initialHealthReads >= 1 && initialHealthReads <= 2,
      'health consumers should share their initial read and the pause watcher should not poll rapidly');

    state.pilotPaused = false;
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.waitForFunction(() => !document.getElementById('startBtn')?.disabled,
      null, { timeout: 10_000 });
    assert.ok(state.healthReads >= 2, 'returning to the page should refresh the paused state');
    assert.equal(await page.locator('#startError').isVisible(), false,
      'the pause error should clear when the server resumes');
    assert.equal(await page.locator('#healthBanner').isVisible(), false,
      'the pause banner should clear when the server resumes');

    await page.locator('#studio label.opt').filter({
      has: page.locator('input[name="platform"][value="twitch"]'),
    }).click();
    await page.locator('#url').fill('https://www.twitch.tv/videos/12345');
    await page.locator('#presets [data-preset="best"]').click();
    await page.locator('label').filter({
      has: page.locator('input[name="resolution"][value="720p"]'),
    }).click();
    const launch = page.waitForResponse((response) => response.url().endsWith('/api/jobs')
      && response.request().method() === 'POST');
    await page.locator('#startBtn').click();
    await launch;
    assert.equal(state.launchCount, 1, 'the invited user can start work without reloading');

    // A separate health failure remains a block after the pilot pause itself clears.
    state.pilotPaused = true;
    state.healthOk = true;
    await page.reload();
    await page.getByText('Новые задачи временно приостановлены. Готовые клипы и история доступны.')
      .first().waitFor({ timeout: 10_000 });
    await page.locator('#studio label.opt').filter({
      has: page.locator('input[name="platform"][value="twitch"]'),
    }).click();
    assert.equal(await page.locator('#startBtn').isDisabled(), true);
    state.pilotPaused = false;
    state.healthOk = false;
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.getByText('Сервис сейчас не может нарезать клипы. Мы уже знаем об этом — попробуйте позже.')
      .first().waitFor({ timeout: 10_000 });
    assert.equal(await page.locator('#healthBanner').isVisible(), true,
      'an unhealthy service should replace the pause banner with its own explanation');
    assert.equal(await page.locator('#startError').isVisible(), true,
      'an unhealthy service should keep its explanation next to Start');
    assert.equal(await page.locator('#startBtn').isDisabled(), true,
      'clearing pilot pause must preserve the independent unhealthy-service block');
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('peakclip:account', {
      detail: { account: { email: 'switched@example.com' } },
    })));
    assert.equal(await page.locator('#startBtn').isDisabled(), true,
      'switching accounts must not reopen Start while health is failing');

    state.healthOk = true;
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.waitForFunction(() => !document.getElementById('startBtn')?.disabled,
      null, { timeout: 10_000 });
    assert.equal(await page.locator('#healthBanner').isVisible(), false,
      'a healthy response should clear the health banner');
    assert.equal(await page.locator('#startError').isVisible(), false,
      'a healthy response should clear the inline health error');

    state.pilotPaused = true;
    await page.reload();
    await page.getByText('Новые задачи временно приостановлены. Готовые клипы и история доступны.')
      .first().waitFor({ timeout: 10_000 });
    // The React form shows Start once a platform is chosen.
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    state.healthMode = 'invalid';
    state.pilotPaused = false;
    const readsBeforeInvalid = state.healthReads;
    const invalidHealthRead = page.waitForResponse((response) => response.url().endsWith('/api/health'));
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await invalidHealthRead;
    assert.ok(state.healthReads > readsBeforeInvalid);
    assert.equal(await page.locator('#startBtn').isDisabled(), true,
      'an invalid health response must preserve the last confirmed pause');
    assert.equal(await page.locator('#healthBanner').textContent(),
      'Новые задачи временно приостановлены. Готовые клипы и история доступны.');

    state.healthMode = 'valid';
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.waitForFunction(() => !document.getElementById('startBtn')?.disabled,
      null, { timeout: 10_000 });

    state.healthMode = 'network';
    state.pilotPaused = false;
    await page.reload();
    await page.getByText('Сервис сейчас не может нарезать клипы. Мы уже знаем об этом — попробуйте позже.')
      .first().waitFor({ timeout: 10_000 });
    // The React form shows Start once a platform is chosen.
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    assert.equal(await page.locator('#startBtn').isDisabled(), true,
      'an initial health connection failure must block Start');
    state.healthMode = 'valid';
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.waitForFunction(() => !document.getElementById('startBtn')?.disabled,
      null, { timeout: 10_000 });

    state.healthOk = false;
    await page.reload();
    await page.getByText('Сервис сейчас не может нарезать клипы. Мы уже знаем об этом — попробуйте позже.')
      .first().waitFor({ timeout: 10_000 });
    state.activeJob = true;
    const activeReadsBefore = state.activeReads;
    const recoveredJob = page.waitForResponse((response) =>
      new URL(response.url()).pathname === '/api/jobs/finished-pilot-job', { timeout: 10_000 });
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('peakclip:account', {
      detail: { account: { email: 'final@example.com' } },
    })));
    await recoveredJob;
    assert.ok(state.activeReads > activeReadsBefore,
      'account adoption should check for an active job');
    assert.ok(state.jobReads >= 1,
      `account adoption should fetch the recovered job (activeReads=${state.activeReads})`);
    const settledReads = state.jobReads;
    assert.ok(settledReads >= 1);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    assert.equal(await page.locator('#startBtn').isDisabled(), true);
    await page.waitForTimeout(1600);
    assert.equal(state.jobReads, settledReads,
      'a finished recovered job must not restart polling because health blocks Start');
  } finally {
    await closeBrowserSite(browser, { close: () => stopChild(vite) });
  }
});
