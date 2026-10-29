const { test } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

test('render retry reuses the exact body and key after a lost response', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/jobRequests.js')).href;
  const { submitRender, waitForRenderAttempt } = await import(moduleUrl);
  const originalFetch = global.fetch;
  const originalStorage = global.sessionStorage;
  const entries = new Map();
  const requests = [];
  global.sessionStorage = {
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, value),
    removeItem: (key) => entries.delete(key),
  };
  global.fetch = async (url, options = {}) => {
    if (url === '/api/auth/me') return { ok: true, json: async () => ({ id: 'account-1' }) };
    requests.push({ url, body: options.body, key: options.headers['Idempotency-Key'] });
    if (requests.length === 1) throw new Error('render reply lost');
    return { ok: true, status: 202, headers: { get: () => null }, json: async () => ({ render_id: 'render-1' }) };
  };
  try {
    const payload = { clip_url: '/files/run/clip.mp4', new_title: 'A title' };
    await assert.rejects(submitRender('title', '/api/clips/rerender-title', payload), /render reply lost/);
    assert.ok(entries.has('peakclip:render-attempt:title:account-1'));
    const response = await submitRender('title', '/api/clips/rerender-title', payload);
    assert.equal(response.status, 202);
    assert.deepEqual(requests[1], requests[0]);
    assert.ok(entries.has('peakclip:render-attempt:title:account-1'),
      '202 keeps its key until polling reaches a terminal state');
    await waitForRenderAttempt(response, 'render-1', () => {}, async () => ({
      ok: true, status: 200, json: async () => ({ status: 'done', results: [{ ok: true }] }),
    }), async () => {});
    assert.equal(entries.has('peakclip:render-attempt:title:account-1'), false);
  } finally {
    global.fetch = originalFetch;
    global.sessionStorage = originalStorage;
  }
});

test('temporary render polling failure retains the accepted idempotency key', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/jobRequests.js')).href;
  const { submitRender, waitForRenderAttempt } = await import(moduleUrl);
  const originalFetch = global.fetch;
  const originalStorage = global.sessionStorage;
  const entries = new Map();
  global.sessionStorage = {
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, value),
    removeItem: (key) => entries.delete(key),
  };
  global.fetch = async (url) => url === '/api/auth/me'
    ? { ok: true, json: async () => ({ id: 'account-1' }) }
    : { ok: true, status: 202, headers: { get: () => null }, json: async () => ({ render_id: 'render-1' }) };
  try {
    const response = await submitRender('framing', '/api/clips/rerender-framing',
      { clip_url: '/files/run/clip.mp4', mode: 'auto' });
    await assert.rejects(waitForRenderAttempt(response, 'render-1', () => {},
      async () => { throw new Error('poll connection lost'); }, async () => {}), /poll connection lost/);
    assert.ok(entries.has('peakclip:render-attempt:framing:account-1'));
    await assert.rejects(waitForRenderAttempt(response, 'render-1', () => {}, async () => ({
      ok: true, status: 200,
      json: async () => ({ status: 'done', results: [{ ok: false, status: 400,
        error_type: 'refusal', error: 'not allowed' }] }),
    }), async () => {}), /not allowed/);
    assert.equal(entries.has('peakclip:render-attempt:framing:account-1'), false,
      'a terminal refusal clears the key for a deliberate new render');
  } finally {
    global.fetch = originalFetch;
    global.sessionStorage = originalStorage;
  }
});

test('terminal capacity and storage outcomes clear the render attempt', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/jobRequests.js')).href;
  const { submitRender, waitForRenderAttempt } = await import(moduleUrl);
  const originalFetch = global.fetch;
  const originalStorage = global.sessionStorage;
  const entries = new Map();
  global.sessionStorage = {
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, value),
    removeItem: (key) => entries.delete(key),
  };
  global.fetch = async (url) => url === '/api/auth/me'
    ? { ok: true, json: async () => ({ id: 'account-1' }) }
    : { ok: true, status: 202, headers: { get: () => null }, json: async () => ({ render_id: 'render-1' }) };
  try {
    for (const [errorType, status] of [['capacity', 503], ['storage', 507]]) {
      const response = await submitRender('title', '/api/clips/rerender-title',
        { clip_url: '/files/run/clip.mp4', new_title: errorType });
      await assert.rejects(waitForRenderAttempt(response, 'render-1', () => {}, async () => ({
        ok: true, status: 200,
        json: async () => ({ status: 'done', results: [{ ok: false, status, error_type: errorType, error: errorType }] }),
      }), async () => {}), new RegExp(errorType));
      assert.equal(entries.has(response.renderAttempt.storageKey), false,
        `${errorType} is a terminal item failure and clears its key`);
    }
    const response = await submitRender('framing', '/api/clips/rerender-framing',
      { clip_url: '/files/run/clip.mp4', mode: 'auto' });
    await assert.rejects(waitForRenderAttempt(response, 'render-1', () => {}, async () => ({
      ok: true, status: 200, json: async () => ({ status: 'error', error: 'worker failed' }),
    }), async () => {}), /worker failed/);
    assert.equal(entries.has(response.renderAttempt.storageKey), false,
      'terminal render status error clears the key');
  } finally {
    global.fetch = originalFetch;
    global.sessionStorage = originalStorage;
  }
});

test('expired session on render POST retains the 401 response status for UI handling', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/jobRequests.js')).href;
  const { submitRender } = await import(moduleUrl);
  const originalFetch = global.fetch;
  const originalStorage = global.sessionStorage;
  global.sessionStorage = {
    getItem: () => null,
    setItem: () => {},
    removeItem: () => {},
  };
  global.fetch = async (url) => url === '/api/auth/me'
    ? { ok: true, json: async () => ({ id: 'account-1' }) }
    : { ok: false, status: 401, headers: { get: () => null },
        json: async () => ({ detail: 'Нужно войти' }) };
  try {
    for (const operation of ['title', 'framing']) {
      const response = await submitRender(operation, `/api/clips/rerender-${operation}`,
        { clip_url: '/files/run/clip.mp4' });
      assert.equal(response.status, 401);
      assert.equal((await response.json()).detail, 'Нужно войти');
    }
  } finally {
    global.fetch = originalFetch;
    global.sessionStorage = originalStorage;
  }
});

test('temporary 503 and missing render status preserve the accepted key', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/jobRequests.js')).href;
  const { submitRender, waitForRenderAttempt } = await import(moduleUrl);
  const originalFetch = global.fetch;
  const originalStorage = global.sessionStorage;
  const entries = new Map();
  global.sessionStorage = {
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, value),
    removeItem: (key) => entries.delete(key),
  };
  global.fetch = async (url) => url === '/api/auth/me'
    ? { ok: true, json: async () => ({ id: 'account-1' }) }
    : { ok: true, status: 202, headers: { get: () => null }, json: async () => ({ render_id: 'render-1' }) };
  try {
    const response = await submitRender('framing', '/api/clips/rerender-framing',
      { clip_url: '/files/run/clip.mp4', mode: 'auto' });
    for (const pollResponse of [
      { ok: false, status: 503, json: async () => ({ detail: 'busy' }) },
      { ok: false, status: 404, json: async () => ({ detail: 'missing' }) },
    ]) {
      await assert.rejects(waitForRenderAttempt(response, 'render-1', () => {}, async () => pollResponse,
        async () => {}));
      assert.ok(entries.has(response.renderAttempt.storageKey));
    }
  } finally {
    global.fetch = originalFetch;
    global.sessionStorage = originalStorage;
  }
});

test('render retry adopts an anonymous attempt after identity lookup recovers', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/jobRequests.js')).href;
  const { clearRenderAttempt, submitRender } = await import(moduleUrl);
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
  global.fetch = async (url, options = {}) => {
    if (url === '/api/auth/me') {
      if (++identityLookups === 1) throw new Error('identity lookup lost');
      return { ok: true, json: async () => ({ id: 'account-1' }) };
    }
    sentKeys.push(options.headers['Idempotency-Key']);
    if (sentKeys.length === 1) throw new Error('render reply lost');
    return { ok: true, status: 202, headers: { get: () => null }, json: async () => ({ render_id: 'render-1' }) };
  };
  try {
    const payload = { clip_url: '/files/run/clip.mp4', new_title: 'A title' };
    await assert.rejects(submitRender('title', '/api/clips/rerender-title', payload), /render reply lost/);
    assert.ok(entries.has('peakclip:render-attempt:title:anon'));
    const response = await submitRender('title', '/api/clips/rerender-title', payload);
    assert.equal(response.status, 202);
    assert.deepEqual(sentKeys, [sentKeys[0], sentKeys[0]]);
    assert.ok(entries.has('peakclip:render-attempt:title:account-1'),
      'accepted attempt moves to the resolved account and remains until polling finishes');
    clearRenderAttempt(response.renderAttempt);
    assert.equal(entries.size, 0);
  } finally {
    global.fetch = originalFetch;
    global.sessionStorage = originalStorage;
  }
});

test('render retries survive 503 and 429, while operation keys stay separate', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/jobRequests.js')).href;
  const { clearRenderAttempt, submitRender } = await import(moduleUrl);
  const originalFetch = global.fetch;
  const originalStorage = global.sessionStorage;
  const entries = new Map();
  const requests = [];
  let responseNumber = 0;
  global.sessionStorage = {
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, value),
    removeItem: (key) => entries.delete(key),
  };
  global.fetch = async (url, options = {}) => {
    if (url === '/api/auth/me') return { ok: true, json: async () => ({ id: 'account-1' }) };
    requests.push({ url, body: options.body, key: options.headers['Idempotency-Key'] });
    const status = [503, 202, 429, 202][responseNumber++];
    return { ok: status < 400, status, headers: { get: () => null }, json: async () => ({ render_id: 'render-1' }) };
  };
  try {
    const titlePayload = { clip_url: '/files/run/clip.mp4', new_title: 'A title' };
    const framingPayload = { clip_url: '/files/run/clip.mp4', mode: 'auto' };
    await submitRender('title', '/api/clips/rerender-title', titlePayload);
    const titleAccepted = await submitRender('title', '/api/clips/rerender-title', titlePayload);
    await submitRender('framing', '/api/clips/rerender-framing', framingPayload);
    const framingAccepted = await submitRender('framing', '/api/clips/rerender-framing', framingPayload);
    assert.equal(requests[0].key, requests[1].key, '503 must retain the title attempt');
    assert.equal(requests[2].key, requests[3].key, '429 must retain the framing attempt');
    assert.notEqual(requests[0].key, requests[2].key, 'different render operations need distinct keys');
    assert.equal(entries.size, 2, 'accepted 202 responses keep records until polling completes');
    clearRenderAttempt(titleAccepted.renderAttempt);
    clearRenderAttempt(framingAccepted.renderAttempt);
    assert.equal(entries.size, 0);
  } finally {
    global.fetch = originalFetch;
    global.sessionStorage = originalStorage;
  }
});

test('a definitive render 4xx clears its attempt', async () => {
  const moduleUrl = pathToFileURL(path.join(__dirname, '../../frontend/src/jobRequests.js')).href;
  const { submitRender } = await import(moduleUrl);
  const originalFetch = global.fetch;
  const originalStorage = global.sessionStorage;
  const entries = new Map();
  global.sessionStorage = {
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, value),
    removeItem: (key) => entries.delete(key),
  };
  global.fetch = async (url) => url === '/api/auth/me'
    ? { ok: true, json: async () => ({ id: 'account-1' }) }
    : { ok: false, status: 400, headers: { get: () => null }, json: async () => ({ detail: 'invalid' }) };
  try {
    await submitRender('title-batch', '/api/clips/rerender-title-batch', { items: [] });
    assert.equal(entries.size, 0);
  } finally {
    global.fetch = originalFetch;
    global.sessionStorage = originalStorage;
  }
});
