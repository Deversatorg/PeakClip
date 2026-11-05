// Общий стенд е0: настоящий Vite и Chromium, API из эталонов, внешняя сеть закрыта.
const { spawn } = require('node:child_process');
const { createServer } = require('node:net');
const { once } = require('node:events');
const fs = require('node:fs');
const path = require('node:path');

const FRONTEND = path.resolve(__dirname, '../..');

function within(promise, ms, label, onTimeout = () => {}) {
  let timer;
  return Promise.race([
    Promise.resolve(promise),
    new Promise((_, reject) => {
      timer = setTimeout(async () => {
        try { await onTimeout(); } catch { /* retain the close timeout as the failure */ }
        reject(new Error(`${label} close timed out after ${ms}ms`));
      }, ms);
    }),
  ]).finally(() => clearTimeout(timer));
}

async function killOwnTree(child) {
  if (!child?.pid || child.pid === process.pid || child.exitCode !== null) return;
  if (process.platform !== 'win32') { child.kill('SIGKILL'); return; }
  // A PID from our own spawn (or Playwright's browser.process), never a process name.
  const killer = spawn('taskkill', ['/PID', String(child.pid), '/T', '/F'],
    { windowsHide: true, stdio: 'ignore' });
  await within(new Promise(resolve => {
    killer.once('exit', resolve);
    killer.once('error', resolve);
  }), 3000, 'Process tree');
}

async function stopChild(child, { timeoutMs = 10_000 } = {}) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  const exited = new Promise(resolve => {
    child.once('exit', resolve);
    child.once('error', resolve);
  });
  child.kill();
  await within(exited, timeoutMs, 'Vite', () => killOwnTree(child));
}

async function closeBrowserSite(browser, site, { browserTimeoutMs = 10_000, siteTimeoutMs = 15_000 } = {}) {
  const errors = [];
  if (browser) {
    try {
      await within(browser.close(), browserTimeoutMs, 'Browser',
        () => killOwnTree(browser.process?.()));
    } catch (error) { errors.push(error); }
  }
  if (site) {
    try { await within(site.close(), siteTimeoutMs, 'Vite'); }
    catch (error) { errors.push(error); }
  }
  if (errors.length === 1) throw errors[0];
  if (errors.length) throw new AggregateError(errors, 'Browser and Vite close failed');
}

function playwrightModule() {
  try { return require(process.env.PEAKCLIP_PLAYWRIGHT_PATH || path.join(FRONTEND, 'node_modules/playwright')); }
  catch (error) {
    if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') throw error;
    return null;
  }
}

async function startSite({ frontend = FRONTEND, preview = false } = {}) {
  const probe = createServer();
  probe.listen(0, '127.0.0.1');
  await once(probe, 'listening');
  const port = probe.address().port;
  await new Promise(resolve => probe.close(resolve));
  const args = [path.join(FRONTEND, 'node_modules/vite/bin/vite.js'), ...(preview ? ['preview'] : []),
    '--host', '127.0.0.1', '--port', String(port), '--strictPort'];
  const child = spawn(process.execPath, args, { cwd: frontend, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
  let output = '';
  child.stdout.on('data', b => { output = (output + b).slice(-5000); });
  child.stderr.on('data', b => { output = (output + b).slice(-5000); });
  const close = () => stopChild(child);
  const base = `http://127.0.0.1:${port}`;
  try {
    const deadline = Date.now() + 30_000;
    while (Date.now() < deadline) {
      if (child.exitCode !== null) throw new Error(`Vite exited: ${output}`);
      try { if ((await fetch(base)).ok) return { base, close }; } catch { /* starting */ }
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    throw new Error(`Vite not ready: ${output}`);
  } catch (error) { await close(); throw error; }
}

function fixture(route, scenario, source = 'm') {
  const root = path.join(FRONTEND, 'test/fixtures/api');
  const index = JSON.parse(fs.readFileSync(path.join(root, 'index.json'), 'utf8'));
  const record = index.records.find(r => r.source === source && r.route === route && r.scenario === scenario);
  if (!record?.file) throw new Error(`Missing ${source} fixture ${route}: ${scenario}`);
  return JSON.parse(fs.readFileSync(path.join(root, record.file), 'utf8'));
}

function withPilotReady(record) {
  return { ...record, response: { ...record.response, body: { ...record.response.body, pilotPaused: false } } };
}

async function mockHome(page, base, handlers = {}) {
  const seen = [];
  const unexpected = [];
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', msg => { if (msg.text().startsWith('Legacy init:')) errors.push(msg.text()); });
  await page.addInitScript(() => { localStorage.setItem('ui_lang', 'ru'); localStorage.setItem('peakclip_dev_mode', '0'); });
  const routes = new Map([
    // Слитый сервер — production: health всегда сообщает pilotPaused (P 542d7c5),
    // новая форма без него запуск не открывает. Снятый ответ M этого поля не знает.
    ['/api/health', withPilotReady(fixture('GET /api/health', 'guest'))],
    ['/api/auth/me', fixture('GET /api/auth/me', 'owner')],
    ['/api/account/quota', fixture('GET /api/account/quota', 'owner')],
    ['/api/jobs/active', fixture('GET /api/jobs/active', 'none')],
    ...['youtube/info', 'twitch/info', 'twitch/clip-info', 'kick/info'].map(p => [`/api/${p}`, fixture(`GET /api/${p}`, 'ok')]),
  ]);
  await page.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    // Внешние шрифты/виджеты тоже не посещаем. Все API обязаны быть объявлены.
    if (url.origin !== base) return route.abort();
    // В dev эти пути проксируются на backend; smoke не должен обращаться к живому стеку.
    if (url.pathname.startsWith('/files/') || url.pathname.startsWith('/fonts/')) return route.abort();
    if (!url.pathname.startsWith('/api/')) return route.continue();
    seen.push({ path: url.pathname, method: request.method(), query: Object.fromEntries(url.searchParams) });
    const custom = handlers[`${request.method()} ${url.pathname}`];
    if (custom) {
      const answer = typeof custom === 'function' ? await custom(request, url) : custom;
      if (answer.abort) return route.abort(answer.abort);
      return route.fulfill({ status: answer.status, contentType: 'application/json',
        headers: answer.headers, body: JSON.stringify(answer.body) });
    }
    // P 9d3f9e4: если JASSUB не запустился (медленная машина, нагрузка), плеер
    // просит у сервера статичный кадр с субтитрами. Синтетическая картинка 1×1,
    // а не эталон: сценарии проверяют панель, а не то, успела ли загрузиться wasm.
    if (request.method() === 'GET' && url.pathname === '/api/clips/subtitles/frame') {
      return route.fulfill({ status: 200, contentType: 'image/png', body: Buffer.from(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64') });
    }
    if (request.method() !== 'GET') { unexpected.push(request.method() + ' ' + url.pathname); return route.abort(); }
    let answer = routes.get(url.pathname)?.response;
    if (url.pathname === '/api/model/status') {
      const track = url.searchParams.get('track') || 'active';
      answer = fixture('GET /api/model/status', `${track}_owner_ready`).response;
    }
    // Эти необязательные подсистемы пока вне каталога снятых ответов.
    // Явные синтетические ответы, не выдаваем их за эталоны сервера.
    if (url.pathname === '/api/lore/status') answer = { status: 200, body: { post_count: 0, fact_count: 0 }, headers: {} };
    if (url.pathname === '/api/title-style') answer = { status: 200, body: { profiles: {} }, headers: {} };
    // Production account banner has a compact response; the absence of a job
    // is synthetic because the catalog only has its queued-job fixture.
    if (url.pathname === '/api/account/active-job') answer = { status: 200, body: { job: null }, headers: {} };
    if (!answer) { unexpected.push(request.method() + ' ' + url.pathname); return route.abort(); }
    return route.fulfill({ status: answer.status, contentType: 'application/json',
      headers: answer.headers, body: JSON.stringify(answer.body) });
  });
  return { seen, unexpected, errors };
}

/* Форма запуска — React (старая удалена в этапе 5, порция 5.3). Сценарии
   результатов и редактора запускают прогон через неё (порция 5.1). */
async function formReady(page, state) {
  await page.locator('#react-run-shell').waitFor({ timeout: 10_000 });
  const required = ['/api/health', '/api/auth/me', '/api/account/quota', '/api/jobs/active'];
  const deadline = Date.now() + 10_000;
  while (!required.every(path => state.seen.some(r => r.path === path))) {
    if (Date.now() >= deadline) throw new Error(`Home requests incomplete: ${JSON.stringify(state.seen)}; ${state.errors}`);
    await new Promise(resolve => setTimeout(resolve, 25));
  }
}

const pickLabel = (page, name, value) =>
  page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).first().click();

/* Открыть главную, заполнить форму и нажать «Запустить».
   looks — пары [name, value] радиокнопок вида (качество, вертикаль). */
async function startRun(page, base, state, { platform = 'twitch', mode = 'clip', url, looks = [], query = '' } = {}) {
  await page.goto(`${base}/${query}`, { waitUntil: 'domcontentloaded' });
  await formReady(page, state);
  await pickLabel(page, 'platform', platform);
  if (mode) await pickLabel(page, 'mode', mode);
  await page.locator('#url').fill(url);
  for (const [name, value] of looks) await pickLabel(page, name, value);
  await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
  await page.locator('#startBtn').click();
}

module.exports = { FRONTEND, playwrightModule, startSite, stopChild, closeBrowserSite, fixture, mockHome, formReady, startRun };
