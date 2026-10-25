import type { FootagePick } from '../../shared/media/footage'
import type { FootageState } from '../../shared/storage/footageStore'

export interface FootageStatus {
  text: string
  kind?: string
}

/** Stable, immutable snapshot consumed by React and legacy adapters. */
export interface FootageSelectionSnapshot extends FootageState {
  status: FootageStatus | null
}

const EMPTY_SNAPSHOT: FootageSelectionSnapshot = Object.freeze({
  pick: null,
  burned: null,
  status: null,
})

function copyPick(pick: FootagePick | null): FootagePick | null {
  return pick ? Object.freeze({ ...pick }) : null
}

function copyStatus(status: FootageStatus | null): FootageStatus | null {
  return status ? Object.freeze({ ...status }) : null
}

function sameRecord(a: object | null, b: object | null): boolean {
  if (a === b) return true
  if (!a || !b) return false
  const ak = Object.keys(a) as Array<keyof typeof a>
  const bk = Object.keys(b)
  return ak.length === bk.length && ak.every(key =>
    Object.prototype.hasOwnProperty.call(b, key) && a[key] === (b as never)[key])
}

/** Owns footage picks and their transient panel status independently of card DOM. */
export class FootageSelectionStore {
  private readonly snapshots = new Map<string, FootageSelectionSnapshot>()
  private readonly listeners = new Map<string, Set<() => void>>()

  getSnapshot = (key: string): FootageSelectionSnapshot => this.snapshots.get(key) ?? EMPTY_SNAPSHOT

  get(key: string): FootageSelectionSnapshot { return this.getSnapshot(key) }

  has(key: string): boolean { return this.snapshots.has(key) }

  ensure(key: string, initial: FootageState = { pick: null, burned: null }): FootageSelectionSnapshot {
    if (!this.snapshots.has(key)) this.replace(key, initial, null)
    return this.getSnapshot(key)
  }

  subscribe = (key: string, listener: () => void): (() => void) => {
    let listeners = this.listeners.get(key)
    if (!listeners) this.listeners.set(key, listeners = new Set())
    listeners.add(listener)
    return () => {
      listeners?.delete(listener)
      if (listeners?.size === 0) this.listeners.delete(key)
    }
  }

  setState(key: string, state: FootageState): FootageSelectionSnapshot {
    const current = this.getSnapshot(key)
    return this.replace(key, state, current.status)
  }

  setPick(key: string, pick: FootagePick | null): FootageSelectionSnapshot {
    const current = this.getSnapshot(key)
    return this.replace(key, { pick, burned: current.burned }, current.status)
  }

  updatePick(
    key: string,
    update: Partial<FootagePick> | ((pick: FootagePick) => FootagePick | null),
  ): FootageSelectionSnapshot {
    const current = this.getSnapshot(key)
    if (!current.pick) return current
    const next = typeof update === 'function' ? update({ ...current.pick }) : { ...current.pick, ...update }
    return this.replace(key, { pick: next, burned: current.burned }, current.status)
  }

  setBurned(key: string, burned: string | null): FootageSelectionSnapshot {
    const current = this.getSnapshot(key)
    return this.replace(key, { pick: current.pick, burned }, current.status)
  }

  setStatus(key: string, status: FootageStatus | null): FootageSelectionSnapshot {
    const current = this.getSnapshot(key)
    return this.replace(key, current, status)
  }

  clear(key: string): void {
    if (!this.snapshots.has(key)) return
    this.snapshots.delete(key)
    this.notify(key)
  }

  clearAll(): void {
    const keys = new Set([...this.snapshots.keys(), ...this.listeners.keys()])
    this.snapshots.clear()
    for (const key of keys) this.notify(key)
  }

  private replace(key: string, state: FootageState, status: FootageStatus | null): FootageSelectionSnapshot {
    const current = this.getSnapshot(key)
    const pick = copyPick(state.pick)
    const copiedStatus = copyStatus(status)
    if (current.burned === state.burned && sameRecord(current.pick, pick) && sameRecord(current.status, copiedStatus)) {
      if (!this.snapshots.has(key)) this.snapshots.set(key, current)
      return current
    }
    const next = Object.freeze({ pick, burned: state.burned, status: copiedStatus })
    this.snapshots.set(key, next)
    this.notify(key)
    return next
  }

  private notify(key: string): void {
    for (const listener of this.listeners.get(key) || []) listener()
  }
}

export const footageSelectionStore = new FootageSelectionStore()
