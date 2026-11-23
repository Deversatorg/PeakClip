import { fetchActiveJob, fetchJob, READ_TIMEOUT_MS, type ActiveReply, type StateReply } from '../../shared/api/jobs'
import type { ActiveJob, JobStatus } from '../../shared/api/jobTypes'
import { loadAccount, refreshAccount } from '../../useAccount'
import { forgetRun, ownerTag, rememberRun, watchedRun } from '../../shared/storage/runMark'
import { JobWatch, type WatchEvent } from './jobWatch'
import { isTerminalJob } from './jobStatus'

const RECHECK_MS = 10_000

export interface RunState {
  active: boolean
  jobId: string | null
  jobKind: ActiveJob['kind'] | null
  status: string | null
  percent: number | null
  snapshot: JobStatus | null
  startedAt: string | null
  owner: string | null
  epoch: number
  logFrom: number
  failures: number
  /** Название из описания задания (для баннера), пока сервер его прислал. */
  title: string | null
  /** Прогон этого владельца, конец которого стор увидел в этой вкладке. */
  ended: string | null
}

export type Recovery =
  | { kind: 'active'; job: ActiveJob }
  | { kind: 'finished'; jobId: string }
  | { kind: 'none' | 'stale' }

interface StoreDeps {
  active: (signal: AbortSignal) => Promise<ActiveReply>
  job: (jobId: string, logFrom: number, signal: AbortSignal) => Promise<StateReply>
  account: () => Promise<{ email?: string | null } | null>
  /** 401 от опроса или поиска: перечитать аккаунт (P feaa8bb). Ответ без
   * аккаунта начнёт новую эпоху — опрос встанет, панель и баннер сбросятся. */
  signedOut: () => void
  hidden: () => boolean
  storage: () => Storage | null
  events: () => Window | null
  page: () => Document | null
}

export const browserDeps: StoreDeps = {
  active: signal => fetchActiveJob({ signal, timeoutMs: READ_TIMEOUT_MS }),
  job: (id, from, signal) => fetchJob(id, from, { signal, timeoutMs: READ_TIMEOUT_MS }),
  account: loadAccount,
  signedOut: () => { void refreshAccount() },
  hidden: () => typeof document !== 'undefined' && document.hidden,
  storage: () => { try { return typeof localStorage === 'undefined' ? null : localStorage } catch { return null } },
  events: () => typeof window === 'undefined' ? null : window,
  page: () => typeof document === 'undefined' ? null : document,
}

export const emptyRunState: RunState = {
  active: false, jobId: null, jobKind: null, status: null, percent: null, snapshot: null,
  startedAt: null, owner: null, epoch: 0, logFrom: 0, failures: 0, title: null, ended: null,
}

/** Единственный источник задания для главной и шапки. UI подписывается, но не опрашивает сам. */
export class RunStore {
  private readonly deps: StoreDeps
  private state: RunState = emptyRunState
  private listeners = new Set<() => void>()
  private ownerReady = false
  private watcher: JobWatch
  private legacyListener: ((event: WatchEvent) => void) | null = null
  private discovery: Promise<ActiveReply> | null = null
  private discoveryController: AbortController | null = null
  private lastDiscovery: { epoch: number; at: number; reply: ActiveReply } | null = null
  private timer: ReturnType<typeof setTimeout> | null = null
  private attached = false

  constructor(deps: StoreDeps = browserDeps) {
    this.deps = deps
    this.watcher = new JobWatch({
      fetch: deps.job, hidden: deps.hidden,
      current: (id, epoch) => this.state.jobId === id && this.state.epoch === epoch,
      emit: event => this.onWatch(event),
    })
  }

  getSnapshot = (): RunState => this.state

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    this.attach()
    if (!this.watcher.id) queueMicrotask(() => { if (this.listeners.size && !this.watcher.id) void this.discover() })
    return () => {
      this.listeners.delete(listener)
      if (!this.listeners.size && !this.watcher.id) this.detach()
    }
  }

  private publish(patch: Partial<RunState>): void {
    const next = { ...this.state, ...patch }
    if (Object.keys(patch).every(key => Object.is(this.state[key as keyof RunState], next[key as keyof RunState]))) return
    this.state = next
    for (const listener of this.listeners) listener()
  }

  private attach(): void {
    if (this.attached) return
    this.attached = true
    this.deps.events()?.addEventListener('peakclip:run', this.onRunEvent as EventListener)
    this.deps.events()?.addEventListener('peakclip:account', this.onAccountEvent as EventListener)
    this.deps.page()?.addEventListener('visibilitychange', this.onVisible)
  }

  private detach(): void {
    if (!this.attached) return
    this.attached = false
    this.deps.events()?.removeEventListener('peakclip:run', this.onRunEvent as EventListener)
    this.deps.events()?.removeEventListener('peakclip:account', this.onAccountEvent as EventListener)
    this.deps.page()?.removeEventListener('visibilitychange', this.onVisible)
    if (this.timer) clearTimeout(this.timer)
    this.timer = null
    this.discoveryController?.abort()
    this.lastDiscovery = null
  }

  private onVisible = (): void => {
    if (this.deps.hidden()) return
    if (this.watcher.id) void this.watcher.tick(true)
    else void this.discover()
  }

  private onRunEvent = (event: CustomEvent<{ jobId?: string; active?: boolean; source?: string }>): void => {
    const detail = event.detail || {}
    if (detail.source === 'runStore') return
    if (this.watcher.id) return // ответ профиля не вправе завершить наблюдение главной
    if (!detail.active && detail.jobId && this.state.jobId && detail.jobId !== this.state.jobId) return
    this.publish({ active: !!detail.active, jobId: detail.active ? detail.jobId || null : null,
      jobKind: detail.active && detail.jobId === this.state.jobId ? this.state.jobKind : null,
      status: detail.active ? this.state.status : null })
    this.scheduleDiscovery()
  }

  private onAccountEvent = (event: CustomEvent<{ account?: { email?: string | null } | null }>): void => {
    this.setOwner(event.detail?.account ?? null, true)
    if (this.listeners.size && !this.watcher.id) void this.discover()
  }

  setOwner(account: { email?: string | null } | null, fromAccountEvent = false, keepDiscovery = false): void {
    const owner = ownerTag(account)
    if (!this.ownerReady) {
      this.ownerReady = true
      if (fromAccountEvent) {
        this.watcher.stop()
        this.legacyListener = null
        if (!keepDiscovery) this.discoveryController?.abort()
        this.publish({ ...emptyRunState, owner, epoch: this.state.epoch + 1 })
      } else this.publish({ owner })
      return
    }
    if (owner === this.state.owner) return
    this.watcher.stop()
    this.legacyListener = null
    if (!keepDiscovery) this.discoveryController?.abort()
    const storage = this.deps.storage()
    if (storage) forgetRun(storage)
    this.publish({ ...emptyRunState, owner, epoch: this.state.epoch + 1 })
    this.scheduleDiscovery()
    if (!this.listeners.size) this.detach()
  }

  private scheduleDiscovery(): void {
    if (this.timer) clearTimeout(this.timer)
    this.timer = null
    if (!this.state.active || !this.listeners.size || this.watcher.id) return
    this.timer = setTimeout(() => {
      if (!this.deps.hidden()) void this.discover()
      else this.scheduleDiscovery()
    }, RECHECK_MS)
  }

  /** Шапка и восстановление разделяют один GET /api/jobs/active. */
  async discover(): Promise<ActiveReply> {
    if (this.discovery && !this.discoveryController?.signal.aborted) return this.discovery
    const controller = new AbortController()
    this.discoveryController = controller
    const epochBeforeAccount = this.state.epoch
    const promise = (async (): Promise<ActiveReply> => {
      const account = await this.deps.account()
      if (controller.signal.aborted || epochBeforeAccount !== this.state.epoch) return { kind: 'failed', reason: 'network', status: 0 }
      this.setOwner(account, false, true)
      const epoch = this.state.epoch
      const reply = await this.deps.active(controller.signal)
      if (controller.signal.aborted || epoch !== this.state.epoch) return { kind: 'failed', reason: 'network', status: 0 }
      this.lastDiscovery = { epoch, at: Date.now(), reply }
      if (reply.kind === 'failed' && reply.status === 401) this.deps.signedOut()
      if (!this.watcher.id) {
        if (reply.kind === 'job') this.publish({ active: true, jobId: reply.job.job_id, jobKind: reply.job.kind,
          status: reply.job.status || null, startedAt: reply.job.started_at || reply.job.queued_at || null,
          title: reply.job.title || (reply.job.job_id === this.state.jobId ? this.state.title : null), ended: null })
        else if ((reply.kind === 'none' || (reply.kind === 'failed' && reply.reason === 'status')) &&
          !(this.state.snapshot && this.state.status && isTerminalJob(this.state.status))) {
          // Только «идущего нет» означает конец прогона; отказ (например, 401) — нет.
          const ended = reply.kind === 'none' && this.state.active && this.state.jobId ? this.state.jobId : this.state.ended
          this.publish({ active: false, jobId: null, jobKind: null, status: null, percent: null, snapshot: null, title: null, ended })
        }
        this.scheduleDiscovery()
      }
      return reply
    })().catch((): ActiveReply => ({ kind: 'failed', reason: 'network', status: 0 }))
      .finally(() => {
        if (this.discoveryController === controller) {
          this.discoveryController = null
          this.discovery = null
        }
      })
    this.discovery = promise
    return promise
  }

  async recover({ fresh = false }: { fresh?: boolean } = {}): Promise<Recovery> {
    const epoch = this.state.epoch
    const recent = this.lastDiscovery
    const reply = this.discovery ? await this.discovery
      : !fresh && recent && recent.epoch === epoch && Date.now() - recent.at < RECHECK_MS
        ? recent.reply : await this.discover()
    if (epoch !== this.state.epoch) return { kind: 'stale' }
    if (reply.kind === 'job') return { kind: 'active', job: reply.job }
    if (reply.kind !== 'none') return { kind: 'none' }
    const storage = this.deps.storage()
    const jobId = storage ? watchedRun(storage, this.state.owner) : null
    return jobId ? { kind: 'finished', jobId } : { kind: 'none' }
  }

  watch(jobId: string, startedAt: string | null, listener: (event: WatchEvent) => void,
    jobKind: ActiveJob['kind'] | null = null): () => void {
    this.discoveryController?.abort()
    this.legacyListener = listener
    this.publish({ active: true, jobId, jobKind, status: 'queued', percent: null, snapshot: null,
      startedAt, logFrom: 0, failures: 0, title: jobId === this.state.jobId ? this.state.title : null, ended: null })
    this.attach()
    this.watcher.start(jobId, this.state.epoch)
    this.scheduleDiscovery()
    const epoch = this.state.epoch
    void this.deps.account().then(account => {
      if (this.state.epoch !== epoch || this.state.jobId !== jobId || !this.state.active) return
      this.setOwner(account)
      const storage = this.deps.storage()
      if (storage) rememberRun(storage, jobId, this.state.owner)
    }).catch(() => { /* метка необязательна */ })
    this.announce(jobId, true)
    return () => { if (this.state.epoch === epoch && this.watcher.id === jobId) this.stopWatching() }
  }

  stopWatching(): void {
    this.watcher.stop()
    this.legacyListener = null
    this.scheduleDiscovery()
    if (!this.listeners.size) this.detach()
  }

  async tick(): Promise<void> { await this.watcher.tick(true) }

  finish(jobId: string, status: string | null = null): void {
    if (this.state.jobId !== jobId) return
    const finalStatus = status || this.state.status
    if (!this.state.active && !this.watcher.id && !this.legacyListener && this.state.status === finalStatus) return
    this.stopWatching()
    const storage = this.deps.storage()
    if (storage) forgetRun(storage, jobId)
    this.publish({ active: false, status: finalStatus, ended: jobId })
    this.announce(jobId, false)
  }

  adopt(jobId: string, data: JobStatus): void {
    this.stopWatching()
    this.publish({ active: !isTerminalJob(data.status), jobId, jobKind: data.job?.kind ?? null, status: data.status,
      percent: data.progress?.percent ?? null, snapshot: data, logFrom: data.log_total || 0 })
  }

  forget(jobId?: string | null): void {
    const storage = this.deps.storage()
    if (storage) forgetRun(storage, jobId)
  }

  announce(jobId: string, active: boolean): void {
    this.deps.events()?.dispatchEvent(new CustomEvent('peakclip:run',
      { detail: { jobId, active, source: 'runStore' } }))
  }

  private onWatch(event: WatchEvent): void {
    if (event.kind === 'snapshot') {
      this.publish({ active: !isTerminalJob(event.data.status), jobId: event.jobId,
        status: event.data.status, jobKind: event.data.job?.kind ?? this.state.jobKind,
        percent: event.data.progress?.percent ?? null,
        snapshot: event.data, logFrom: event.data.log_total ?? this.watcher.cursor, failures: 0,
        startedAt: this.state.startedAt || event.data.job?.started_at || event.data.job?.queued_at || null,
        title: this.state.title || event.data.job?.title || null })
    } else if (event.kind === 'offline') this.publish({ failures: event.failures })
    else if (event.kind === 'signin' && event.first) this.deps.signedOut()
    this.legacyListener?.(event)
    if ((event.kind === 'snapshot' && isTerminalJob(event.data.status)) || event.kind === 'gone') {
      if (this.state.jobId === event.jobId) this.finish(event.jobId, event.kind === 'snapshot' ? event.data.status : null)
    }
  }
}

export const runStore = new RunStore()
