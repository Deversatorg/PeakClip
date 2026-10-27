import type { StateReply } from '../../shared/api/jobs'
import type { JobStatus } from '../../shared/api/jobTypes'
import { isTerminalJob } from './jobStatus'

export type WatchEvent =
  | { kind: 'snapshot'; jobId: string; data: JobStatus; recovered: boolean }
  | { kind: 'offline'; jobId: string; failures: number }
  | { kind: 'signin'; jobId: string; first: boolean }
  | { kind: 'gone'; jobId: string }

interface WatchDeps {
  fetch: (jobId: string, logFrom: number, signal: AbortSignal) => Promise<StateReply>
  hidden: () => boolean
  current: (jobId: string, epoch: number) => boolean
  emit: (event: WatchEvent) => void
}

/** Один интервал и не более одного GET в полёте. DOM и React здесь нет. */
export class JobWatch {
  private readonly deps: WatchDeps
  private jobId: string | null = null
  private epoch = 0
  private timer: ReturnType<typeof setInterval> | null = null
  private controller: AbortController | null = null
  private busy = false
  private generation = 0
  private hiddenTicks = 0
  private failures = 0
  private signinShown = false
  private offlineShown = false
  private logFrom = 0

  constructor(deps: WatchDeps) { this.deps = deps }

  get id(): string | null { return this.jobId }
  get cursor(): number { return this.logFrom }
  get failureCount(): number { return this.failures }

  start(jobId: string, epoch: number): void {
    if (this.jobId === jobId && this.epoch === epoch && this.timer) return
    this.stop()
    this.jobId = jobId
    this.epoch = epoch
    this.timer = setInterval(() => { void this.tick() }, 1200)
  }

  stop(): void {
    this.generation++
    if (this.timer) clearInterval(this.timer)
    this.timer = null
    this.controller?.abort()
    this.controller = null
    this.jobId = null
    this.busy = false
    this.failures = 0
    this.signinShown = false
    this.offlineShown = false
    this.hiddenTicks = 0
    this.logFrom = 0
  }

  /** Возврат вкладки вызывает tick(true); обычный такт в фоне — каждый четвёртый. */
  async tick(force = false): Promise<void> {
    const jobId = this.jobId
    if (!jobId || this.busy) return
    if (!force && this.deps.hidden() && ++this.hiddenTicks % 4 !== 0) return
    this.busy = true
    const generation = this.generation
    const epoch = this.epoch
    const controller = new AbortController()
    this.controller = controller
    let reply: StateReply
    try {
      reply = await this.deps.fetch(jobId, this.logFrom, controller.signal)
    } catch {
      reply = { kind: 'failed', reason: 'network', status: 0 }
    } finally {
      if (this.controller === controller) this.controller = null
    }
    if (generation !== this.generation) return
    if (!this.deps.current(jobId, epoch)) {
      this.busy = false
      return
    }
    this.busy = false

    if (reply.kind === 'gone') {
      this.stop()
      this.deps.emit({ kind: 'gone', jobId })
      return
    }
    if (reply.kind === 'signin') {
      const first = !this.signinShown
      this.signinShown = true
      this.deps.emit({ kind: 'signin', jobId, first })
      return
    }
    if (reply.kind === 'failed') {
      this.failures++
      if (this.failures >= 3) {
        this.offlineShown = true
        this.deps.emit({ kind: 'offline', jobId, failures: this.failures })
      }
      return
    }

    const recovered = this.offlineShown || this.signinShown
    this.failures = 0
    this.signinShown = false
    this.offlineShown = false
    if (typeof reply.data.log_total === 'number') this.logFrom = reply.data.log_total
    if (isTerminalJob(reply.data.status)) this.stop()
    this.deps.emit({ kind: 'snapshot', jobId, data: reply.data, recovered })
  }
}
