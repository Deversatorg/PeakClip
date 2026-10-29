import test from 'node:test';
import assert from 'node:assert/strict';
import { createAuthMutationQueue } from '../src/authMutationQueue.js';

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

test('newer sign-in waits for the older response before changing the session', async () => {
  const queue = createAuthMutationQueue();
  const first = deferred();
  const second = deferred();
  const sent = [];
  const adopted = [];

  const loginA = queue.run(async () => {
    sent.push('A');
    const account = await first.promise;
    adopted.push(account);
    return { ok: true, account };
  });
  const loginB = queue.run(async () => {
    sent.push('B');
    const account = await second.promise;
    adopted.push(account);
    return { ok: true, account };
  });

  await Promise.resolve();
  assert.deepEqual(sent, ['A']);
  first.resolve('A');
  assert.deepEqual(await loginA, { ok: true, account: 'A', stale: true });
  await Promise.resolve();
  assert.deepEqual(sent, ['A', 'B']);
  second.resolve('B');
  assert.deepEqual(await loginB, { ok: true, account: 'B', stale: false });
  assert.deepEqual(adopted, ['A', 'B']);
});

test('a failed latest sign-in leaves the earlier successful session visible', async () => {
  const queue = createAuthMutationQueue();
  const adopted = [];
  const first = queue.run(async () => {
    adopted.push('A');
    return { ok: true, account: 'A' };
  });
  const second = queue.run(async () => ({ ok: false, error: 'credentials_invalid' }));

  assert.equal((await first).stale, true);
  assert.deepEqual(await second,
    { ok: false, error: 'credentials_invalid', stale: false });
  assert.deepEqual(adopted, ['A']);
});
