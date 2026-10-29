const LIFETIME_MS = 24 * 60 * 60 * 1000

export interface ClipOpsAttempt {
  slot: string
  key: string
}

/** Keep the key for the exact operation until its outcome is known. */
export function takeClipOpsAttempt(jobId: string, path: string, body: string): ClipOpsAttempt {
  const slot = 'peakclip:clip-op:' + encodeURIComponent(JSON.stringify([jobId, path, body]))
  const now = Date.now()
  try {
    const stored = JSON.parse(sessionStorage.getItem(slot) || 'null') as { key?: unknown; createdAt?: unknown } | null
    if (stored && typeof stored.key === 'string' && typeof stored.createdAt === 'number'
      && now - stored.createdAt < LIFETIME_MS) return { slot, key: stored.key }
    sessionStorage.removeItem(slot)
  } catch { /* Browser storage may be unavailable. */ }
  const key = typeof crypto !== 'undefined' && crypto.randomUUID
    ? crypto.randomUUID() : `${now}-${Math.random().toString(16).slice(2)}`
  try { sessionStorage.setItem(slot, JSON.stringify({ key, createdAt: now })) }
  catch { /* The request can still run, but a reload cannot replay its key. */ }
  return { slot, key }
}

export function clearClipOpsAttempt(attempt: ClipOpsAttempt | null): void {
  if (!attempt) return
  try { sessionStorage.removeItem(attempt.slot) } catch { /* ignored */ }
}
