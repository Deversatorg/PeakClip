import { fetchHealthResponse, type Health } from '../../shared/api/health'

export type HealthState =
  | { status: 'unknown'; data: null }
  /** data есть, если ответ пришёл, но без pilotPaused: флаги (auth, lab) читаются, запуск закрыт. */
  | { status: 'unconfirmed'; data: Health | null }
  | { status: 'ready' | 'paused' | 'unavailable'; data: Health }

export interface RawHealth { ok: boolean; status: number; data: unknown }

const UNKNOWN: HealthState = { status: 'unknown', data: null }
const UNCONFIRMED: HealthState = { status: 'unconfirmed', data: null }
const RETRY_MS = 30_000

export class HealthStore {
  private readonly request: () => Promise<RawHealth>
  private readonly page: Document | null
  private state: HealthState = UNKNOWN
  private listeners = new Set<() => void>()
  private pending: Promise<RawHealth> | null = null
  private lastRaw: RawHealth | null = null
  private timer: ReturnType<typeof setTimeout> | null = null
  private attached = false

  constructor(
    request: () => Promise<RawHealth> = fetchHealthResponse,
    page: Document | null = typeof document === 'undefined' ? null : document,
  ) {
    this.request = request
    this.page = page
  }

  getSnapshot = (): HealthState => this.state

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    if (!this.attached) {
      this.attached = true
      this.page?.addEventListener('visibilitychange', this.onVisible)
      queueMicrotask(() => {
        if (!this.listeners.size) return
        void this.load().catch(() => {})
        if (this.lastRaw) this.scheduleRetry()
      })
    }
    return () => {
      this.listeners.delete(listener)
      if (!this.listeners.size) {
        this.attached = false
        this.page?.removeEventListener('visibilitychange', this.onVisible)
        this.clearTimer()
      }
    }
  }

  /** Legacy may consume the original body while React reads the validated state. */
  load = (force = false): Promise<RawHealth> => {
    if (this.pending) return this.pending
    if (!force && this.lastRaw) return Promise.resolve(this.lastRaw)
    const flight = this.request().then(raw => {
      this.lastRaw = raw
      this.settle(this.classify(raw))
      return raw
    }, error => {
      this.lastRaw = null
      this.settle(UNCONFIRMED)
      throw error
    }).finally(() => {
      this.pending = null
      this.scheduleRetry()
    })
    this.pending = flight
    return flight
  }

  refresh = (): Promise<RawHealth> => this.load(true)

  private classify(raw: RawHealth): HealthState {
    if (!raw.ok || !raw.data || typeof raw.data !== 'object') return UNCONFIRMED
    const data = raw.data as Partial<Health>
    if (typeof data.ok !== 'boolean' ||
      (data.pilotPaused !== undefined && typeof data.pilotPaused !== 'boolean')) return UNCONFIRMED
    const health = { ...data, ok: data.ok, pilotPaused: data.pilotPaused ?? false } as Health
    // P 542d7c5: сервер production всегда сообщает паузу. Ответ без неё (старый
    // сервер, прокси) не подтверждает, что запускать можно, но флаги остаются.
    if (data.pilotPaused === undefined) return { status: 'unconfirmed', data: health }
    return { status: !health.ok ? 'unavailable' : health.pilotPaused ? 'paused' : 'ready', data: health }
  }

  /** P ade7c18/542d7c5: неподтверждённый ответ (обрыв, тело без нужных полей)
   * не заменяет подтверждённую паузу или сбой — запуск и так закрыт, а причина
   * остаётся прежней до следующего настоящего ответа. */
  private settle(next: HealthState): void {
    if (next.status === 'unconfirmed' && (this.state.status === 'paused' || this.state.status === 'unavailable')) return
    this.setState(next)
  }

  private setState(next: HealthState): void {
    this.state = next
    for (const listener of this.listeners) listener()
  }

  private clearTimer(): void {
    if (this.timer !== null) clearTimeout(this.timer)
    this.timer = null
  }

  private scheduleRetry(): void {
    this.clearTimer()
    if (!this.listeners.size || this.state.status === 'ready' || this.page?.hidden) return
    this.timer = setTimeout(() => { void this.refresh().catch(() => {}) }, RETRY_MS)
  }

  private onVisible = (): void => {
    if (this.page?.hidden || this.state.status === 'ready') return
    this.clearTimer()
    void this.refresh().catch(() => {})
  }
}

export const healthStore = new HealthStore()
