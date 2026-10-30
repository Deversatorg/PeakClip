const { test } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

test('a lost launch reply keeps the same idempotency key across a failed identity lookup', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/jobRequests.js')).href;
  const { clearJobAttempt, submitJob } = await import(moduleUrl);
  const originalFetch = global.fetch;
  const originalStorage = global.sessionStorage;
  const entries = new Map();
  const sentKeys = [];
  let identityLookups = 0;
  global.sessionStorage = {
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, value),
    removeItem: (key) => entries.delete(key),
  };
  global.fetch = async (url, options) => {
    if (url === '/api/auth/me') {
      identityLookups += 1;
      if (identityLookups === 1) throw new Error('identity lookup lost');
      return { ok: true, json: async () => ({ id: 'account-1' }) };
    }
    assert.equal(url, '/api/jobs');
    sentKeys.push(options.headers['Idempotency-Key']);
    if (sentKeys.length === 1) throw new Error('launch reply lost');
    return { ok: true, status: 202, json: async () => ({ job_id: 'job-1' }) };
  };
  try {
    const payload = { url: 'https://twitch.tv/videos/123', top: 1 };
    await assert.rejects(submitJob('/api/jobs', payload, { actor: 'account-1' }),
      /launch reply lost/);
    assert.ok(entries.has('peakclip:job-attempt:account-1'));
    const response = await submitJob('/api/jobs', payload, { actor: 'account-1' });
    assert.equal(response.status, 202);
    assert.deepEqual(sentKeys, [sentKeys[0], sentKeys[0]]);
    assert.equal(entries.has('peakclip:job-attempt:account-1'), false);
    entries.set('peakclip:job-attempt:account-1', 'pending');
    clearJobAttempt('account-1');
    assert.equal(entries.has('peakclip:job-attempt:account-1'), false,
      'finding an active job must discard a stale attempt');
  } finally {
    global.fetch = originalFetch;
    global.sessionStorage = originalStorage;
  }
});

test('a stalled launch times out and preserves its idempotency key for retry', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/jobRequests.js')).href;
  const { submitJob } = await import(moduleUrl);
  const originalFetch = global.fetch;
  const originalStorage = global.sessionStorage;
  const entries = new Map();
  const sentKeys = [];
  global.sessionStorage = {
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, value),
    removeItem: (key) => entries.delete(key),
  };
  global.fetch = async (url, options = {}) => {
    if (url === '/api/auth/me') return { ok: true, json: async () => ({ id: 'account-1' }) };
    sentKeys.push(options.headers['Idempotency-Key']);
    if (sentKeys.length > 1) return { ok: true, status: 202,
      json: async () => ({ job_id: 'job-1' }) };
    return new Promise((resolve, reject) => {
      options.signal?.addEventListener('abort', () => reject(new Error('request aborted')));
    });
  };
  try {
    const payload = { url: 'https://twitch.tv/videos/123', top: 1 };
    await assert.rejects(submitJob('/api/jobs', payload,
      { actor: 'account-1', timeoutMs: 20 }), /request aborted/);
    assert.ok(entries.has('peakclip:job-attempt:account-1'));
    await submitJob('/api/jobs', payload, { actor: 'account-1', timeoutMs: 20 });
    assert.deepEqual(sentKeys, [sentKeys[0], sentKeys[0]]);
    assert.equal(entries.has('peakclip:job-attempt:account-1'), false);
  } finally {
    global.fetch = originalFetch;
    global.sessionStorage = originalStorage;
  }
});

test('a launch reply with a stalled JSON body also times out', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/jobRequests.js')).href;
  const { submitJob } = await import(moduleUrl);
  const originalFetch = global.fetch;
  const originalStorage = global.sessionStorage;
  const entries = new Map();
  global.sessionStorage = {
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, value),
    removeItem: (key) => entries.delete(key),
  };
  global.fetch = async (url, options = {}) => {
    if (url === '/api/auth/me') return { ok: true, json: async () => ({ id: 'account-1' }) };
    return {
      ok: true, status: 202,
      json: () => new Promise((resolve, reject) => {
        options.signal.addEventListener('abort', () => reject(new Error('body aborted')));
      }),
    };
  };
  try {
    await assert.rejects(submitJob('/api/jobs', { top: 1 },
      { actor: 'account-1', timeoutMs: 20 }), /body aborted/);
    assert.ok(entries.has('peakclip:job-attempt:account-1'));
  } finally {
    global.fetch = originalFetch;
    global.sessionStorage = originalStorage;
  }
});
