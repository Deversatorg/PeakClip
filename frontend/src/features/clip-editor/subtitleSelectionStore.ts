import {
  SUB_LAST_KEY,
  changeSubtitleState,
  normalizeSubState,
  parseSavedSubtitleState,
  subtitlePreferenceKey,
  subtitleStateFromVersion,
  type SubtitleState,
} from './subtitleModel'

type SubtitleChange =
  | { kind: 'toggle' }
  | { kind: 'style'; value: string }
  | { kind: 'position'; value: string }

type SubtitleVersion = { active?: boolean; subtitles?: unknown }

export interface SubtitleStorage {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
}

export interface SubtitleSelectionInit {
  runId?: string | null
  candidateId?: string | null
  versions?: readonly SubtitleVersion[] | null
}

const DEFAULT_STATE = normalizeSubState({})

function browserStorage(): SubtitleStorage | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage
  } catch {
    return null
  }
}

/** Owns subtitle choices independently from the legacy card DOM. */
export class SubtitleSelectionStore {
  private readonly states = new Map<string, SubtitleState>()
  private readonly preferenceKeys = new Map<string, string>()
  private readonly listeners = new Map<string, Set<() => void>>()
  private readonly storage: SubtitleStorage | null

  constructor(storage: SubtitleStorage | null = browserStorage()) {
    this.storage = storage
  }

  getSnapshot = (key: string): SubtitleState => this.states.get(key) ?? DEFAULT_STATE

  get(key: string): SubtitleState | undefined { return this.states.get(key) }

  has(key: string): boolean { return this.states.has(key) }

  subscribe = (key: string, listener: () => void): (() => void) => {
    let listeners = this.listeners.get(key)
    if (!listeners) this.listeners.set(key, listeners = new Set())
    listeners.add(listener)
    return () => {
      listeners?.delete(listener)
      if (listeners?.size === 0) this.listeners.delete(key)
    }
  }

  /** Saved preference wins, then the active version, then the last-used style. */
  initialize(key: string, input: SubtitleSelectionInit = {}): SubtitleState {
    const preferenceKey = subtitlePreferenceKey(input.runId, input.candidateId)
    if (this.states.has(key)) {
      this.preferenceKeys.set(key, preferenceKey)
      return this.getSnapshot(key)
    }

    let state: SubtitleState | null = null
    try {
      state = preferenceKey ? parseSavedSubtitleState(this.storage?.getItem(preferenceKey) ?? null) : null
    } catch {
      state = null
    }

    if (!state) {
      const active = (input.versions || []).find(version => version.active)
      const burned = active ? active.subtitles || null : null
      state = subtitleStateFromVersion(burned, burned && burned !== 'off' ? 'tiktok_classic' : this.lastStyle())
    }

    this.states.set(key, state)
    this.preferenceKeys.set(key, preferenceKey)
    return state
  }

  /** Compatibility entry point for legacy cards: candidate_id and versions live on the clip. */
  ensure(key: string, clip: { candidate_id?: string | null; versions?: readonly SubtitleVersion[] | null },
    runId?: string | null): SubtitleState {
    return this.initialize(key, { runId, candidateId: clip.candidate_id, versions: clip.versions })
  }

  set(key: string, value: SubtitleState): SubtitleState {
    const state = normalizeSubState(value)
    this.update(key, state)
    return state
  }

  save(key: string, value: SubtitleState, runId?: string | null, candidateId?: string | null): SubtitleState {
    if (runId !== undefined || candidateId !== undefined) {
      this.preferenceKeys.set(key, subtitlePreferenceKey(runId, candidateId))
    }
    const state = normalizeSubState(value)
    this.update(key, state)
    this.persist(key, state)
    return state
  }

  change(key: string, change: SubtitleChange, runId?: string | null, candidateId?: string | null): SubtitleState {
    const state = this.save(key, changeSubtitleState(this.getSnapshot(key), change), runId, candidateId)
    try { this.storage?.setItem(SUB_LAST_KEY, state.style) }
    catch { /* Last-used style is optional. */ }
    return state
  }

  /** Apply a render/version result using the legacy editor's existing rules. */
  applyVersion(key: string, burned: unknown): SubtitleState {
    if (!burned) return this.getSnapshot(key)
    const state = burned === 'off'
      ? this.set(key, { ...this.getSnapshot(key), enabled: false })
      : this.set(key, normalizeSubState({ enabled: true, ...(burned as object) }))
    this.persist(key, state)
    return state
  }

  clear(key?: string): void {
    if (key !== undefined) {
      this.states.delete(key)
      this.preferenceKeys.delete(key)
      this.notify(key)
      return
    }
    const keys = new Set([...this.states.keys(), ...this.listeners.keys()])
    this.states.clear()
    this.preferenceKeys.clear()
    for (const item of keys) this.notify(item)
  }

  private lastStyle(): string {
    try {
      const style = this.storage?.getItem(SUB_LAST_KEY)
      return typeof style === 'string' && style ? style : 'tiktok_classic'
    } catch {
      return 'tiktok_classic'
    }
  }

  private update(key: string, state: SubtitleState): void {
    const previous = this.states.get(key)
    if (previous && previous.enabled === state.enabled && previous.style === state.style &&
        previous.position === state.position) return
    this.states.set(key, state)
    this.notify(key)
  }

  private persist(key: string, state: SubtitleState): void {
    try {
      const preferenceKey = this.preferenceKeys.get(key)
      if (preferenceKey) this.storage?.setItem(preferenceKey, JSON.stringify(state))
    } catch {
      // Storage is optional; the in-memory selection remains usable.
    }
  }

  private notify(key: string): void {
    for (const listener of this.listeners.get(key) || []) listener()
  }
}

export const subtitleSelectionStore = new SubtitleSelectionStore()
