/* Сохранение попытки отправки в sessionStorage и защита от дублирования */
import { waitForRender } from './renderPolling.js';

const PREFIX = 'peakclip:job-attempt:';
const RENDER_PREFIX = 'peakclip:render-attempt:';
const LAUNCH_TIMEOUT_MS = 30_000;

export async function fetchWithTimeout(url, options = {}, timeoutMs = 8_000,
                                       readResponse = (response) => response) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, { ...options, signal: controller.signal });
    return await readResponse(response);
  } finally {
    clearTimeout(timer);
  }
}

async function cacheJson(response) {
  const data = await response.json();
  return { ok: response.ok, status: response.status, headers: response.headers,
           json: async () => data };
}

export function clearJobAttempt(actor) {
  try {
    sessionStorage.removeItem(PREFIX + (actor || 'anon'));
  } catch {
    // Ignore sessionStorage exceptions.
  }
}

export function jobError(detail, retryAfter) {
  const code = typeof detail === 'object' ? detail?.code : detail;
  const messages = {
    active_job: 'У аккаунта уже есть активная задача. Дождитесь её завершения.',
    rate_limited: 'Слишком частые запуски.',
    queue_full: 'Очередь заполнена. Попробуйте позже.',
    queue_unavailable: 'Очередь временно недоступна. Попробуйте позже.',
    disk_space_low: 'На сервере мало свободного места. Попробуйте позже.',
    processing_disabled: 'Создание задач для этого аккаунта отключено.',
    maintenance: 'Сервис временно закрыт на обслуживание.',
    idempotency_conflict: 'Параметры ранее отправленного запроса отличаются.',
    clip_limit_exceeded: 'Превышен доступный аккаунту лимит клипов.',
    email_not_verified: 'Подтвердите адрес электронной почты перед запуском.',
    quota_exhausted: 'Исчерпан лимит минут по тарифу.',
    storage_exhausted: 'Лимит хранения готовых клипов исчерпан. Удалите старые нарезки или дождитесь их очистки.',
  };
  return (messages[code] || (typeof code === 'string' ? code : 'Не удалось принять задачу'))
    + (retryAfter ? ` Повторите через ${retryAfter} с.` : '');
}

async function identity() {
  try {
    const data = await fetchWithTimeout('/api/auth/me', {credentials: 'same-origin'},
      8_000, (response) => response.ok ? response.json() : null);
    if (!data) return null;
    return String(data.id || data.email || 'user');
  } catch {
    return null;
  }
}

async function transmit(storageKey, attempt) {
  const response = await fetchWithTimeout(attempt.url, {
    method: 'POST',
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      'Idempotency-Key': attempt.key,
    },
    body: attempt.body,
  }, LAUNCH_TIMEOUT_MS, cacheJson);

  if (response.ok || (response.status >= 400 && response.status < 500 && response.status !== 429)) {
    try {
      sessionStorage.removeItem(storageKey);
    } catch {
      // Ignore sessionStorage exceptions
    }
  }
  return response;
}

export async function submitJob(url, payload, options = {}) {
  // Prefer the current server identity, but keep the account already shown in
  // the form if this separate lookup fails just before the POST.
  const actor = await identity() || options.actor;
  const storageKey = PREFIX + (actor || 'anon');
  const body = JSON.stringify(payload);
  let attempt = null;
  try {
    attempt = JSON.parse(sessionStorage.getItem(storageKey) || 'null');
  } catch {
    attempt = null;
  }
  if (attempt && (attempt.url !== url || attempt.body !== body)) {
    try {
      sessionStorage.removeItem(storageKey);
    } catch {
      // Ignore
    }
    attempt = null;
  }
  attempt = attempt || {
    url,
    body,
    key: (typeof crypto !== 'undefined' && crypto.randomUUID)
      ? crypto.randomUUID()
      : (Math.random().toString(36).substring(2) + Date.now().toString(36)),
  };
  try {
    sessionStorage.setItem(storageKey, JSON.stringify(attempt));
  } catch {
    // Ignore storage quota errors
  }

  const headers = {
    'Content-Type': 'application/json',
    'Idempotency-Key': attempt.key,
    ...(options.headers || {}),
  };

  const response = await fetchWithTimeout(attempt.url, {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: attempt.body,
  }, options.timeoutMs ?? LAUNCH_TIMEOUT_MS, cacheJson);

  if (response.ok || (response.status >= 400 && response.status < 500 && response.status !== 429)) {
    try {
      sessionStorage.removeItem(storageKey);
    } catch {
      // Ignore
    }
  }
  return response;
}

// A render action has its own retry namespace so a pending title edit cannot
// replace a launch request or a framing edit. Keep multiple bodies per
// operation because separate clip cards can be edited while another request
// is still waiting for its response.
export async function submitRender(operation, url, payload, options = {}) {
  const actor = await identity() || options.actor;
  const storageKey = `${RENDER_PREFIX}${encodeURIComponent(operation)}:${actor || 'anon'}`;
  const anonymousStorageKey = `${RENDER_PREFIX}${encodeURIComponent(operation)}:anon`;
  const body = JSON.stringify(payload);
  const readAttempts = (key) => {
    try {
      const stored = JSON.parse(sessionStorage.getItem(key) || '[]');
      return Array.isArray(stored) ? stored : [];
    } catch {
      return [];
    }
  };
  let attempts = readAttempts(storageKey);
  let attempt = attempts.find((candidate) => candidate.url === url && candidate.body === body);
  // If the identity lookup failed on the previous attempt, adopt its anonymous
  // record when a later retry can identify the same signed-in account.
  if (!attempt && actor && storageKey !== anonymousStorageKey) {
    const anonymousAttempts = readAttempts(anonymousStorageKey);
    attempt = anonymousAttempts.find((candidate) => candidate.url === url && candidate.body === body);
    if (attempt) {
      attempts.push(attempt);
      try {
        sessionStorage.setItem(storageKey, JSON.stringify(attempts));
        const remainingAnonymous = anonymousAttempts.filter((candidate) => candidate !== attempt);
        if (remainingAnonymous.length) {
          sessionStorage.setItem(anonymousStorageKey, JSON.stringify(remainingAnonymous));
        } else {
          sessionStorage.removeItem(anonymousStorageKey);
        }
      } catch {
        // Ignore sessionStorage exceptions.
      }
    }
  }
  if (!attempt) {
    attempt = {
      url,
      body,
      key: (typeof crypto !== 'undefined' && crypto.randomUUID)
        ? crypto.randomUUID()
        : (Math.random().toString(36).substring(2) + Date.now().toString(36)),
    };
    attempts.push(attempt);
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(attempts));
    } catch {
      // Ignore sessionStorage exceptions.
    }
  }

  const response = await fetchWithTimeout(url, {
    method: 'POST',
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      'Idempotency-Key': attempt.key,
      ...(options.headers || {}),
    },
    body: attempt.body,
  }, options.timeoutMs ?? LAUNCH_TIMEOUT_MS, cacheJson);

  const renderAttempt = { storageKey, key: attempt.key };
  response.renderAttempt = renderAttempt;
  if ((response.ok && response.status !== 202) ||
      (response.status >= 400 && response.status < 500 && response.status !== 429)) {
    clearRenderAttempt(renderAttempt);
  }
  return response;
}

export function clearRenderAttempt(renderAttempt) {
  if (!renderAttempt?.storageKey || !renderAttempt?.key) return;
  try {
    const stored = JSON.parse(sessionStorage.getItem(renderAttempt.storageKey) || '[]');
    if (!Array.isArray(stored)) return;
    const remaining = stored.filter((candidate) => candidate.key !== renderAttempt.key);
    if (remaining.length) sessionStorage.setItem(renderAttempt.storageKey, JSON.stringify(remaining));
    else sessionStorage.removeItem(renderAttempt.storageKey);
  } catch {
    // Ignore sessionStorage exceptions.
  }
}

export async function waitForRenderAttempt(response, renderId, onStatus = () => {},
  fetcher = fetch, delay) {
  try {
    const result = await waitForRender(renderId, onStatus, fetcher, delay);
    clearRenderAttempt(response?.renderAttempt);
    return result;
  } catch (error) {
    // A worker refusal or terminal failure needs a fresh key for a deliberate
    // new render. Network errors and unavailable status reads keep the key.
    if (error?.renderTerminal === true) {
      clearRenderAttempt(response?.renderAttempt);
    }
    throw error;
  }
}

export async function recoverJobRequest() {
  const actor = await identity();
  const storageKey = PREFIX + (actor || 'anon');
  let attempt = null;
  try {
    attempt = JSON.parse(sessionStorage.getItem(storageKey) || 'null');
  } catch {
    return null;
  }
  if (!attempt) return null;
  const response = await transmit(storageKey, attempt);
  const data = await response.json();
  if (!response.ok) {
    throw new Error(jobError(data.detail, response.headers.get('Retry-After')));
  }
  return data.job_id;
}
