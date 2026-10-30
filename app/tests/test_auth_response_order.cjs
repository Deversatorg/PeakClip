// Two overlapping login forms must not let the older response win the cookie.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { createServer } = require('node:net');
const fs = require('node:fs');
const path = require('node:path');

const FRONTEND = path.resolve(__dirname, '../../frontend');
const VITE = path.join(FRONTEND, 'node_modules/vite/bin/vite.js');

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

async function freePort() {
  const server = createServer();
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  await new Promise((resolve) => server.close(resolve));
  return port;
}

test('overlapping logins and cross-tab changes preserve the current session', async (t) => {
  let playwright;
  try {
    playwright = require(process.env.PEAKCLIP_PLAYWRIGHT_PATH || 'playwright');
  } catch {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') throw new Error('Playwright required');
    t.skip('Playwright unavailable');
    return;
  }
  assert.ok(fs.existsSync(VITE));
  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const vite = spawn(process.execPath, [VITE, '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: FRONTEND, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true,
  });
  let viteOutput = '';
  vite.stdout.on('data', (chunk) => { viteOutput += chunk.toString(); });
  vite.stderr.on('data', (chunk) => { viteOutput += chunk.toString(); });
  let browser;
  try {
    let ready = false;
    for (let i = 0; i < 200; i += 1) {
      if (vite.exitCode !== null) throw new Error(`Vite exited (${vite.exitCode})`);
      try { ready = (await fetch(base)).ok; } catch { /* starting */ }
      if (ready) break;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    assert.ok(ready, `Vite did not start: ${viteOutput.slice(-1000)}`);
    browser = await playwright.chromium.launch({ headless: true });
    const context = await browser.newContext();
    const page = await context.newPage();
    const first = deferred();
    const second = deferred();
    const sawFirst = deferred();
    const sawSecond = deferred();
    let loginGates = { alpha: first, beta: second };
    let seenLogins = { alpha: sawFirst, beta: sawSecond };
    const sent = [];
    const rememberValues = [];
    let session = null;
    let failNextLogout = false;

    const apiRoute = async (route) => {
      const request = route.request();
      const pathname = new URL(request.url()).pathname;
      // The broad Playwright glob also matches Vite source paths such as
      // /src/shared/api/jobs.ts. Those are application modules, not API calls.
      if (!pathname.startsWith('/api/')) return route.continue();
      const json = (body, status = 200) => route.fulfill({
        status, contentType: 'application/json', body: JSON.stringify(body),
      });
      if (pathname === '/api/health') {
        return json({ ok: true, auth: true, lab: false, google: false, pilotPaused: false });
      }
      if (pathname === '/api/auth/me') {
        return session ? json(session) : json({ detail: 'Нужно войти' }, 401);
      }
      if (pathname === '/api/auth/legal') {
        return json({ published: true, termsVersion: 'pilot-v1',
          termsUrl: 'https://pilot.example/terms', privacyUrl: 'https://pilot.example/privacy' });
      }
      if (pathname === '/api/auth/logout' && request.method() === 'POST') {
        if (failNextLogout) {
          failNextLogout = false;
          return json({ detail: 'unavailable' }, 503);
        }
        session = null;
        return route.fulfill({ status: 204, headers: {
          'set-cookie': 'peakclip_session=; Max-Age=0; Path=/; SameSite=Lax',
        } });
      }
      if (pathname === '/api/auth/login' && request.method() === 'POST') {
        const { email, remember } = request.postDataJSON();
        sent.push(email);
        rememberValues.push(remember);
        const who = email === 'alpha@example.com' ? 'alpha' : 'beta';
        seenLogins[who].resolve();
        await loginGates[who].promise;
        session = { name: email.startsWith('alpha') ? 'Alpha' : 'Beta',
          email, role: 'user', plan: 'free', emailVerified: true };
        return route.fulfill({ status: 200, contentType: 'application/json',
          headers: { 'set-cookie': `peakclip_session=${session.name}; Path=/; SameSite=Lax` },
          body: JSON.stringify(session) });
      }
      return json({ detail: 'not_found' }, 404);
    };
    await page.route('**/api/**', apiRoute);

    await page.goto(base);
    await page.locator('.acct__enter').click();
    const login = async (email, remember = true) => {
      await page.locator('.auth__pane--login input[type="email"]').fill(email);
      await page.locator('.auth__pane--login input[type="password"]').fill('good pilot password');
      if (!remember) await page.locator('.auth__pane--login input[type="checkbox"]').uncheck();
      await page.locator('.auth__pane--login .auth__submit').click();
    };
    await login('alpha@example.com');
    await sawFirst.promise;
    await page.locator('.auth__close').click();
    await page.locator('.acct__enter').click();
    await login('beta@example.com');
    assert.deepEqual(sent, ['alpha@example.com'], 'new login must wait for old response');

    first.resolve();
    await sawSecond.promise;
    assert.deepEqual(sent, ['alpha@example.com', 'beta@example.com']);
    assert.equal(await page.locator('.auth__win').count(), 1,
      'old unmounted form must not close the new form');
    second.resolve();
    await page.locator('.acct__btn').waitFor();
    await page.waitForFunction(() => document.querySelector('.acct__btn')?.getAttribute('aria-label')?.includes('Beta'));
    assert.equal(session.email, 'beta@example.com');
    const cookies = await page.context().cookies(base);
    assert.equal(cookies.find((item) => item.name === 'peakclip_session')?.value, 'Beta');

    const otherTab = await context.newPage();
    await otherTab.route('**/api/**', apiRoute);
    await otherTab.goto(base);
    await otherTab.locator('.acct__btn').waitFor();
    await otherTab.locator('.acct__btn').click();
    await otherTab.getByRole('menuitem', { name: /Выйти|Sign out|Wyloguj/i }).click();
    await otherTab.locator('.acct__enter').waitFor();
    await page.bringToFront();
    await page.waitForFunction(() => document.querySelector('.acct__enter'));

    await otherTab.bringToFront();
    await otherTab.locator('.acct__enter').click();
    await otherTab.locator('.auth__pane--login input[type="email"]').fill('alpha@example.com');
    await otherTab.locator('.auth__pane--login input[type="password"]').fill('good pilot password');
    await otherTab.locator('.auth__pane--login input[type="checkbox"]').uncheck();
    await otherTab.locator('.auth__pane--login .auth__submit').click();
    await page.waitForFunction(() => document.querySelector('.acct__btn')?.getAttribute('aria-label')?.includes('Alpha'));
    const switchedCookies = await context.cookies(base);
    assert.equal(switchedCookies.find((item) => item.name === 'peakclip_session')?.value, 'Alpha');

    // A response in one tab must not set its cookie after a later sign-in in
    // another tab. Both pages share one cookie jar, unlike the earlier forms.
    await otherTab.locator('.acct__btn').click();
    await otherTab.getByRole('menuitem', { name: /Выйти|Sign out|Wyloguj/i }).click();
    await page.locator('.acct__enter').waitFor();
    const heldAlpha = deferred();
    const heldBeta = deferred();
    const sawHeldAlpha = deferred();
    const sawHeldBeta = deferred();
    loginGates = { alpha: heldAlpha, beta: heldBeta };
    seenLogins = { alpha: sawHeldAlpha, beta: sawHeldBeta };
    const sentBefore = sent.length;
    await page.locator('.acct__enter').click();
    await login('alpha@example.com');
    await sawHeldAlpha.promise;
    await otherTab.locator('.acct__enter').click();
    await otherTab.locator('.auth__pane--login input[type="email"]').fill('beta@example.com');
    await otherTab.locator('.auth__pane--login input[type="password"]').fill('good pilot password');
    await otherTab.locator('.auth__pane--login .auth__submit').click();
    assert.deepEqual(sent.slice(sentBefore), ['alpha@example.com'],
      'the second tab must wait for the first tab session response');
    heldAlpha.resolve();
    await sawHeldBeta.promise;
    heldBeta.resolve();
    await otherTab.waitForFunction(() => document.querySelector('.acct__btn')?.getAttribute('aria-label')?.includes('Beta'));
    const finalCookies = await context.cookies(base);
    assert.equal(finalCookies.find((item) => item.name === 'peakclip_session')?.value, 'Beta');
    assert.deepEqual(rememberValues, [true, true, false, true, true],
      'the login form must forward the selected remember preference');

    failNextLogout = true;
    await otherTab.locator('.acct__btn').click();
    await otherTab.getByRole('menuitem', { name: /Выйти|Sign out|Wyloguj/i }).click();
    await otherTab.getByRole('alert').waitFor();
    assert.equal(await otherTab.locator('.acct__btn').count(), 1,
      'failed logout must keep the current account visible');
    await otherTab.getByRole('menuitem', { name: /Повторить выход|Retry sign out|Ponów/i }).click();
    await otherTab.locator('.acct__enter').waitFor();
  } finally {
    await browser?.close();
    vite.kill();
  }
});
