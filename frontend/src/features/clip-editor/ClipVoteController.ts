import { sendRating } from '../../clipRating.js'

export interface ClipRating {
  grade: number
  reasons?: string[]
  note?: string
  [key: string]: unknown
}

type RatingValue = ClipRating | null

export type ClipVoteStatus =
  | { kind: 'saved' | 'cleared' }
  | { kind: 'error'; problem: string }

export interface ClipVoteSnapshot {
  readonly saved: RatingValue
  readonly shown: RatingValue
  readonly busy: boolean
  readonly status: ClipVoteStatus | null
}

export type ClipVoteResult = { ok: boolean; rating: RatingValue; problem: string }
export type ClipVoteSend = (runId: string, clipKey: string, rating: RatingValue) => Promise<ClipVoteResult>
export type ClipVoteBuild = (confirmedRating: RatingValue) => RatingValue | undefined
export type ClipVoteListener = () => void

const STATUS_MS = 4000
const defaultSend: ClipVoteSend = async (runId, clipKey, rating) =>
  sendRating(runId, clipKey, rating) as Promise<ClipVoteResult>
const same = (a: RatingValue, b: RatingValue) => JSON.stringify(a) === JSON.stringify(b)
const copy = (value: RatingValue): RatingValue => value == null ? null : structuredClone(value)
const freeze = <T>(value: T): T => {
  if (value && typeof value === 'object' && !Object.isFrozen(value)) {
    Object.values(value).forEach((child) => freeze(child))
    Object.freeze(value)
  }
  return value
}

/** Shared rating state for two views of the same clip. */
export class ClipVoteController {
  private listeners = new Set<ClipVoteListener>()
  private send: ClipVoteSend
  private onSaved?: (rating: RatingValue) => void
  private queue: Promise<void> = Promise.resolve()
  private timer: ReturnType<typeof setTimeout> | undefined
  private serverValue: RatingValue
  private snapshot: ClipVoteSnapshot
  private disposed = false

  constructor(initialRating: RatingValue, send: ClipVoteSend = defaultSend, onSaved?: (rating: RatingValue) => void) {
    this.send = send
    this.onSaved = onSaved
    this.serverValue = copy(initialRating)
    this.snapshot = freeze({ saved: copy(initialRating), shown: copy(initialRating), busy: false, status: null })
  }

  subscribe(listener: ClipVoteListener): () => void {
    if (this.disposed) return () => {}
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  getSnapshot = (): ClipVoteSnapshot => this.snapshot

  setOnSaved(onSaved?: (rating: RatingValue) => void): void {
    this.onSaved = onSaved
  }

  reconcile(serverRating: RatingValue): void {
    if (this.disposed || same(this.serverValue, serverRating)) return
    this.serverValue = copy(serverRating)
    if (!this.snapshot.busy && !same(serverRating, this.snapshot.saved)) {
      this.update({ saved: copy(serverRating), shown: copy(serverRating) })
    }
  }

  act(runId: string, clipKey: string, build: ClipVoteBuild): Promise<void> {
    if (this.disposed) return Promise.resolve()
    const operation = this.queue.then(async () => {
      if (this.disposed) return
      const previous = copy(this.snapshot.saved)
      const next = build(copy(previous))
      if (next === undefined) return
      this.clearTimer()
      this.update({ shown: copy(next), busy: true, status: null })
      let result: ClipVoteResult
      try {
        result = await this.send(runId, clipKey, copy(next))
      } catch {
        result = { ok: false, rating: null, problem: 'failed' }
      }
      if (this.disposed) return
      const truth = result.ok ? copy(result.rating) : previous
      this.update({ saved: truth, shown: copy(truth), busy: false,
        status: result.ok ? { kind: next == null ? 'cleared' : 'saved' } : { kind: 'error', problem: result.problem } })
      if (result.ok) {
        try { this.onSaved?.(copy(truth)) } catch { /* callbacks cannot interrupt settled controller state */ }
        this.timer = setTimeout(() => {
          this.timer = undefined
          if (!this.disposed) this.update({ status: null })
        }, STATUS_MS)
      }
    })
    this.queue = operation.catch(() => {})
    return operation
  }

  clearStatus(): void {
    if (this.disposed || this.snapshot.status === null) return
    this.clearTimer()
    this.update({ status: null })
  }

  dispose(): void {
    this.disposed = true
    this.clearTimer()
    this.listeners.clear()
  }

  private clearTimer(): void {
    if (this.timer !== undefined) clearTimeout(this.timer)
    this.timer = undefined
  }

  private update(patch: Partial<ClipVoteSnapshot>): void {
    this.snapshot = freeze({ ...this.snapshot, ...patch })
    for (const listener of this.listeners) {
      try { listener() } catch { /* one view cannot prevent notifying the other */ }
    }
  }
}
