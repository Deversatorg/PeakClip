export interface RenderPollingError extends Error {
  status: number
  errorType?: string
  renderTerminal: boolean
}

export interface RenderPollingOptions {
  /** Localized message shown when the queue or overall wait has stalled. */
  stuckMessage: string
  onStatus?: (status: string) => void
  fetchImpl?: typeof fetch
  delay?: (ms: number) => Promise<void>
  now?: () => number
  /** Leaving the editor stops client polling; an accepted server render continues. */
  signal?: AbortSignal
}

const POLL_INTERVAL_MS = 1_000
const QUEUED_MAX_MS = 15 * 60 * 1_000
const WAIT_MAX_MS = 35 * 60 * 1_000
const MAX_MISSES = 5

function failure(message: string, status: number, errorType?: string, renderTerminal = false): RenderPollingError {
  return Object.assign(new Error(message), { status, errorType, renderTerminal })
}

/** Poll a render until its first result item completes or the request fails. */
export async function waitForRender<T = unknown>(renderId: string, options: RenderPollingOptions): Promise<T> {
  const fetchImpl = options.fetchImpl ?? fetch
  const signal = options.signal
  const aborted = () => new DOMException('Render polling stopped', 'AbortError')
  const checkAbort = () => { if (signal?.aborted) throw aborted() }
  const wait = (ms: number): Promise<void> => {
    if (!signal) return options.delay?.(ms) ?? new Promise(resolve => setTimeout(resolve, ms))
    return new Promise<void>((resolve, reject) => {
      if (signal.aborted) { reject(aborted()); return }
      let timer: ReturnType<typeof setTimeout> | undefined
      const onAbort = () => { if (timer !== undefined) clearTimeout(timer); signal.removeEventListener('abort', onAbort); reject(aborted()) }
      signal.addEventListener('abort', onAbort, { once: true })
      const finish = (error?: unknown) => {
        signal.removeEventListener('abort', onAbort)
        if (signal.aborted) reject(aborted())
        else if (error !== undefined) reject(error)
        else resolve()
      }
      if (options.delay) options.delay(ms).then(() => finish(), finish)
      else timer = setTimeout(() => finish(), ms)
    })
  }
  const now = options.now ?? Date.now
  const started = now()
  let misses = 0
  let lastStatus = ''
  const report = (status: string): void => {
    if (status === lastStatus) return
    lastStatus = status
    options.onStatus?.(status)
  }

  for (;;) {
    await wait(POLL_INTERVAL_MS)
    checkAbort()
    if (now() - started > WAIT_MAX_MS) throw failure(options.stuckMessage, 503, 'stuck')

    let response: Response
    try {
      response = signal
        ? await fetchImpl(`/api/renders/${encodeURIComponent(renderId)}`, { signal })
        : await fetchImpl(`/api/renders/${encodeURIComponent(renderId)}`)
    } catch (error) {
      checkAbort()
      if (++misses >= MAX_MISSES) {
        if (error && typeof error === 'object') {
          Object.assign(error, { status: 0, errorType: 'network', renderTerminal: false })
        }
        throw error
      }
      continue
    }

    let state: Record<string, unknown>
    try {
      const body: unknown = await response.json()
      state = body && typeof body === 'object' ? body as Record<string, unknown> : {}
    } catch {
      state = {}
    }
    checkAbort()

    if (response.status === 503 && state.detail === 'render_queue_unavailable') {
      report('unavailable')
      if (++misses >= MAX_MISSES) throw failure('render_queue_unavailable', 503, 'busy')
      await wait(30_000)
      continue
    }
    if (response.status >= 500 && ++misses < MAX_MISSES) continue
    misses = 0

    if (response.status === 404) throw failure('render_result_unavailable', 404, 'busy')

    if (!response.ok) {
      throw failure(state.detail ? String(state.detail) : `HTTP ${response.status}`, response.status,
        typeof state.error_type === 'string' ? state.error_type : undefined)
    }
    if (typeof state.status === 'string') report(state.status)
    if (state.status === 'queued' && now() - started > QUEUED_MAX_MS) {
      throw failure(options.stuckMessage, 503, 'stuck')
    }
    if (state.status === 'done') {
      const results = Array.isArray(state.results) ? state.results : []
      const item = results[0] as Record<string, unknown> | undefined
      if (!item) throw failure('render_empty', 500)
      if (!item.ok) {
        const status = typeof item.status === 'number' ? item.status
          : typeof state.http_status === 'number' ? state.http_status : 500
        const errorType = typeof item.error_type === 'string' ? item.error_type
          : typeof state.error_type === 'string' ? state.error_type
            : status === 400 ? 'refusal' : 'error'
        const message = item.refusal || item.error || 'render_failed'
        throw failure(String(message), status, errorType, true)
      }
      return item as T
    }
    if (state.status === 'error') {
      throw failure(typeof state.error === 'string' ? state.error : 'render_failed', 500, 'error', state.retryable !== true)
    }
  }
}
