/* Render retries are tracked separately from job launches. Multiple renders
   can be in flight for different clips, so each namespace stores an array. */

const PREFIX = 'peakclip:render-attempt:'

export interface RenderAttempt {
  storageKey: string
  key: string
  url: string
  body: string
}

interface StoredAttempt {
  url: string
  body: string
  key: string
}

export function renderAttemptStorageKey(operation: string, actor?: string | null): string {
  return `${PREFIX}${encodeURIComponent(operation)}:${actor || 'anon'}`
}

function newKey(): string {
  return typeof crypto !== 'undefined' && crypto.randomUUID
    ? crypto.randomUUID()
    : Math.random().toString(36).substring(2) + Date.now().toString(36)
}

function readAttempts(storageKey: string): StoredAttempt[] {
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(storageKey) || '[]')
    return Array.isArray(stored)
      ? stored.filter((item): item is StoredAttempt =>
        !!item && typeof item === 'object' && typeof item.url === 'string' &&
        typeof item.body === 'string' && typeof item.key === 'string')
      : []
  } catch {
    return []
  }
}

/** Return a stable key for this exact render request, remembering concurrent bodies. */
export function takeRenderAttempt(
  operation: string,
  actor: string | null | undefined,
  url: string,
  body: string,
): RenderAttempt {
  const storageKey = renderAttemptStorageKey(operation, actor)
  let attempts = readAttempts(storageKey)
  let attempt = attempts.find((candidate) => candidate.url === url && candidate.body === body)

  // A request first made while identity was unavailable can be adopted once the
  // same operation and request are retried with a known actor.
  const anonymousStorageKey = renderAttemptStorageKey(operation, null)
  if (!attempt && actor && storageKey !== anonymousStorageKey) {
    const anonymousAttempts = readAttempts(anonymousStorageKey)
    attempt = anonymousAttempts.find((candidate) => candidate.url === url && candidate.body === body)
    if (attempt) {
      attempts = [...attempts, attempt]
      try {
        sessionStorage.setItem(storageKey, JSON.stringify(attempts))
        const remaining = anonymousAttempts.filter((candidate) => candidate.key !== attempt?.key)
        if (remaining.length) sessionStorage.setItem(anonymousStorageKey, JSON.stringify(remaining))
        else sessionStorage.removeItem(anonymousStorageKey)
      } catch {
        // Keep the anonymous record if adoption cannot be persisted.
      }
    }
  }

  if (!attempt) {
    attempt = { url, body, key: newKey() }
    attempts.push(attempt)
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(attempts))
    } catch {
      // Storage may be unavailable; the render can still proceed.
    }
  }
  return { storageKey, key: attempt.key, url: attempt.url, body: attempt.body }
}

/** Remove only this render attempt, preserving other pending clip renders. */
export function clearRenderAttempt(attempt: Pick<RenderAttempt, 'storageKey' | 'key'> | null | undefined): void {
  if (!attempt?.storageKey || !attempt.key) return
  try {
    const attempts = readAttempts(attempt.storageKey)
    const remaining = attempts.filter((candidate) => candidate.key !== attempt.key)
    if (remaining.length) sessionStorage.setItem(attempt.storageKey, JSON.stringify(remaining))
    else sessionStorage.removeItem(attempt.storageKey)
  } catch {
    // Storage may be unavailable.
  }
}
