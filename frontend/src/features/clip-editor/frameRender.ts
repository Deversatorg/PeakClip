import { rerenderFraming } from '../../shared/api/framing'

export interface FrameRenderResult {
  version_id?: string
  active_version?: string
  mode?: string
  template?: string
  [key: string]: unknown
}

export interface FrameRenderStatus {
  kind: string
  text: string
}

export interface FrameRenderMessages {
  processing: string
  queued: string
  queueFull: string
  alreadyQueued: string
  queueUnavailable: string
  resultUnavailable: string
  done: string
  sessionExpired: string
  error: string
}

export interface FrameRenderOptions {
  /** The server render continues after navigation; only this page's UI stops. */
  alive?: () => boolean
  card: HTMLElement
  jobId: unknown
  generation: number
  currentJob: () => unknown
  currentGeneration: () => number
  cardForKey: (key: string) => Element | null
  twinCards: (card: HTMLElement) => HTMLElement[]
  payload: unknown
  waitForRender: (renderId: string, onStatus: (status: string) => void) => Promise<FrameRenderResult>
  applyResult: (card: HTMLElement, result: FrameRenderResult) => void
  setUi: (status: FrameRenderStatus | null, busy?: boolean) => void
  hasState: () => boolean
  currentStatus: () => FrameRenderStatus | null
  askToSignIn: () => void
  messages: FrameRenderMessages
  fetchImpl?: typeof fetch
  actor?: string | null
}

/** Own the request, poll, paired-card update and stale-response guard. */
export async function runFrameRender(options: FrameRenderOptions): Promise<void> {
  const { card, jobId, generation, messages } = options
  const current = () => (options.alive?.() ?? true) && options.currentJob() === jobId
    && options.currentGeneration() === generation
    && card.isConnected && options.cardForKey(card.dataset.clipKey || '') === card

  if (!current()) return
  options.setUi({ kind: 'busy', text: messages.processing }, true)
  try {
    const data = await rerenderFraming<FrameRenderResult>(options.payload, id => {
      if (current()) options.setUi({ kind: 'busy', text: messages.queued }, true)
      return options.waitForRender(id, status => {
        if (!current()) return
        const text = status === 'queued' ? messages.queued
          : status === 'running' ? messages.processing
            : status === 'unavailable' ? messages.queueUnavailable : null
        if (text) options.setUi({ kind: 'busy', text }, true)
      })
    },
      options.fetchImpl ?? fetch, options.actor)
    if (!current()) return

    for (const target of [card, ...options.twinCards(card)]) options.applyResult(target, data)
    options.setUi({ kind: 'success', text: messages.done
      .replace('{version}', String(data.version_id))
      .replace('{mode}', String(data.template || data.mode)) })
  } catch (error) {
    if (!current()) return
    const err = error as { status?: number; errorType?: string; message?: string }
    if (err.status === 401) {
      options.askToSignIn()
      options.setUi({ kind: 'refusal', text: messages.sessionExpired })
      return
    }
    const isRefusal = err.errorType === 'refusal' || err.status === 400
    const admission = err.status === 503 && err.errorType === 'admission-busy'
    const detail = err.status === 404 && err.errorType === 'busy' ? messages.resultUnavailable
      : err.status === 503 && err.errorType === 'busy' ? messages.queueUnavailable
        : admission && err.message === 'render_queue_full' ? messages.queueFull
          : admission && err.message === 'render_already_queued' ? messages.alreadyQueued
            : admission && err.message === 'render_queue_unavailable' ? messages.queueUnavailable
              : err.message || String(error)
    options.setUi({ kind: isRefusal ? 'refusal' : 'error',
      text: isRefusal ? detail : `${messages.error}: ${detail}` })
  } finally {
    if (current() && options.hasState()) options.setUi(options.currentStatus(), false)
  }
}
