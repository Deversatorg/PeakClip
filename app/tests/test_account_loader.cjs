// Run with: node --test tests/test_account_loader.cjs
//
// Account bootstrap must distinguish a confirmed guest (401) from a temporary
// failure, and a late bootstrap response must not overwrite a newer session.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

async function freshAccountModule() {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/accountLoader.js'));
  moduleUrl.searchParams.set('case', String(Math.random()));
  return import(moduleUrl.href);
}

test('a transient first /me failure can recover and publish the account on refresh', async () => {
  let requests = 0;
  const fetcher = async () => {
    requests += 1;
    if (requests === 1) return { ok: false, status: 503 };
    return { ok: true, json: async () => ({ id: 'user-1', email: 'pilot@example.com' }) };
  };
  const { createAccountLoader, retryAccountUntilResolved } = await freshAccountModule();
  const updates = [];
  let resolveRecovered;
  const recovered = new Promise((resolve) => { resolveRecovered = resolve; });
  const loader = createAccountLoader(fetcher, (account) => {
    updates.push(account);
    resolveRecovered(account);
  });
  assert.equal(await loader.loadAccount(), null);
  assert.equal(loader.isLoaded(), false, 'a network failure is not a confirmed guest');
  const timers = [];
  const retry = retryAccountUntilResolved(loader, {
    initialDelayMs: 10,
    maxDelayMs: 20,
    setTimer: (callback, delay) => { timers.push({ callback, delay }); return timers.length; },
    clearTimer: () => {},
  });
  assert.equal(timers[0].delay, 10);
  await timers.shift().callback();
  await recovered;
  assert.deepEqual(updates, [{ id: 'user-1', email: 'pilot@example.com' }],
    'automatic retry publishes the recovered identity so active-run bootstrap can resume');
  assert.equal(requests, 2, 'refresh retries /me after the transient failure');
  retry.cancel();
});

test('refresh response cannot overwrite a newer account switch', async () => {
  let resolveRefresh;
  const { createAccountLoader } = await freshAccountModule();
  const loader = createAccountLoader(() => new Promise((resolve) => { resolveRefresh = resolve; }));
  const refresh = loader.refreshAccount();
  loader.publish({ id: 'new-user', email: 'new@example.com' });
  resolveRefresh({ ok: true, json: async () => ({ id: 'old-user', email: 'old@example.com' }) });
  await refresh;
  assert.deepEqual(await loader.loadAccount(), { id: 'new-user', email: 'new@example.com' });
});

test('useAccount does not present an unresolved bootstrap as a ready guest', () => {
  const source = require('node:fs').readFileSync(
    path.join(__dirname, '../../frontend/src/useAccount.js'), 'utf8');
  assert.match(source, /const resolved = accountLoader\.isLoaded\(\);\s*setReady\(resolved\)/,
    'the guest view stays behind the loading state while /me is retryable');
});

test('a late bootstrap response cannot undo a newer logout/account refresh', async () => {
  let resolveBootstrap;
  let requests = 0;
  const fetcher = () => {
    requests += 1;
    if (requests === 1) return new Promise((resolve) => { resolveBootstrap = resolve; });
    return Promise.resolve({ ok: false, status: 401 });
  };
  const { createAccountLoader } = await freshAccountModule();
  const loader = createAccountLoader(fetcher);
  const bootstrap = loader.loadAccount();
  await loader.refreshAccount();
  resolveBootstrap({ ok: true, json: async () => ({ id: 'old-user', email: 'old@example.com' }) });
  await bootstrap;
  assert.equal(await loader.loadAccount(), null, 'the confirmed guest state wins over stale bootstrap data');
  assert.equal(requests, 2, 'a settled logout state does not trigger another bootstrap');
});
