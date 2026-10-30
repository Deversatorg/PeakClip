import test from 'node:test';
import assert from 'node:assert/strict';
import { handleRenderSessionExpiry } from '../src/renderSessionExpiry.js';

test('render 401 requests sign-in and refreshes the account once', async () => {
  const calls = [];
  const handled = handleRenderSessionExpiry({ status: 401 }, {
    askToSignIn: () => calls.push('sign-in'),
    refreshAccount: () => calls.push('refresh-account'),
  });

  assert.equal(handled, true);
  assert.deepEqual(calls, ['sign-in']);
  await Promise.resolve();
  assert.deepEqual(calls, ['sign-in', 'refresh-account']);
});

test('ordinary render errors keep their existing handling', () => {
  const calls = [];
  const handled = handleRenderSessionExpiry({ status: 503 }, {
    askToSignIn: () => calls.push('sign-in'),
    refreshAccount: () => calls.push('refresh-account'),
  });

  assert.equal(handled, false);
  assert.deepEqual(calls, []);
});
