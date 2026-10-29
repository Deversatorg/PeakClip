import { clearRenderAttempt, takeRenderAttempt } from '../storage/renderAttempt'

export interface RenderRequestError extends Error {
  status: number
  errorType: 'signin' | 'refusal' | 'admission-busy' | 'network' | 'invalid-response' | 'render-failed'
  detail: unknown
  body: unknown
}

export interface RenderRequestOptions<T = unknown> {
  /** Set to null for anonymous requests. Omit to resolve the current account. */
  actor?: string | null
  fetchImpl?: typeof fetch
  /** Covers the POST and reading its response. */
  timeoutMs?: number
  onAccepted?: (data: T) => void | Promise<void>
  waitForRender?: (renderId: string, data: unknown) => Promise<T>
}

function makeError(message: string, status: number, errorType: RenderRequestError['errorType'], body: unknown, detail?: unknown): RenderRequestError {
  return Object.assign(new Error(message), { status, errorType, body, detail })
}

function getDetail(body: unknown): unknown {
  return body && typeof body === 'object' ? (body as { detail?: unknown }).detail : undefined
}

function detailCode(detail: unknown): string | undefined {
  if (typeof detail === 'string') return detail
  return detail && typeof detail === 'object' && typeof (detail as { code?: unknown }).code === 'string'
    ? (detail as { code: string }).code : undefined
}

async function identifyActor(fetchImpl: typeof fetch): Promise<string | null> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 8_000)
  try {
    const response = await fetchImpl('/api/auth/me', { credentials: 'same-origin', signal: controller.signal })
    if (!response.ok) return null
    const data = await response.json() as { id?: unknown; user_id?: unknown; email?: unknown }
    const identity = data.id ?? data.user_id ?? data.email
    return identity == null ? null : String(identity)
  } catch {
    return null
  } finally {
    clearTimeout(timer)
  }
}

/** Submit a render request with a session-persisted idempotency key. */
export async function submitRenderRequest<T = unknown>(
  operation: string,
  url: string,
  payload: unknown,
  options: RenderRequestOptions<T> = {},
): Promise<T> {
  const fetchImpl = options.fetchImpl ?? fetch
  const actor = Object.prototype.hasOwnProperty.call(options, 'actor')
    ? options.actor
    : await identifyActor(fetchImpl)
  const body = JSON.stringify(payload)
  const attempt = takeRenderAttempt(operation, actor, url, body)
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), options.timeoutMs ?? 30_000)
  let response: Response
  let data: unknown
  try {
    try {
      response = await fetchImpl(url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': attempt.key },
        body,
        signal: controller.signal,
      })
    } catch (error) {
      throw makeError(error instanceof Error ? error.message : 'Render request failed', 0, 'network', null)
    }

    // A 401 can have an empty or HTML body; it is never a terminal refusal.
    if (response.status === 401) throw makeError('Sign in required', 401, 'signin', null)

    try { data = await response.json() } catch {
      if (controller.signal.aborted) throw makeError('Render response timed out', 0, 'network', null)
      throw makeError('Render server returned an invalid response', response.status, 'invalid-response', null)
    }
  } finally {
    clearTimeout(timer)
  }
  const detail = getDetail(data)
  const code = detailCode(detail)
  const terminal = !!(detail && typeof detail === 'object' && (detail as { renderTerminal?: unknown }).renderTerminal)
  const message = typeof detail === 'string' ? detail
    : detail && typeof detail === 'object' && typeof (detail as { message?: unknown }).message === 'string'
      ? (detail as { message: string }).message : `HTTP ${response.status}`

  if (response.status >= 200 && response.status < 300 && response.status !== 202) {
    clearRenderAttempt(attempt)
    return data as T
  }
  if (response.status === 202) {
    const renderId = data && typeof data === 'object' && typeof (data as { render_id?: unknown }).render_id === 'string'
      ? (data as { render_id: string }).render_id : null
    if (!renderId) throw makeError('Accepted render response is missing render_id', 202, 'invalid-response', data, detail)
    await options.onAccepted?.(data as T)
    if (options.waitForRender) {
      try {
        const completed = await options.waitForRender(renderId, data)
        clearRenderAttempt(attempt)
        return completed
      } catch (error) {
        if (error && typeof error === 'object' && (error as { renderTerminal?: unknown }).renderTerminal) clearRenderAttempt(attempt)
        throw error
      }
    }
    return data as T
  }
  if (terminal) clearRenderAttempt(attempt)
  else if (response.status >= 400 && response.status < 500 && response.status !== 429) clearRenderAttempt(attempt)
  const busy = ['render_queue_full', 'render_already_queued', 'render_queue_unavailable'].includes(code || '')
  throw makeError(message, response.status,
    busy ? 'admission-busy' : response.status >= 500 ? 'render-failed' : 'refusal', data, detail)
}
