import type { TrackShape } from '../../shared/media/musicLane'

export interface MusicLaneView {
  track: string
  state: 'loading' | 'ready'
  text: string
  shape: (TrackShape & { kind?: string; title?: string; source?: string }) | null
  solo: boolean
  clipAt: number | null
  trackAt: number | null
}

const EMPTY: Readonly<MusicLaneView> = Object.freeze({
  track: '', state: 'loading', text: '', shape: null, solo: false, clipAt: null, trackAt: null,
})

/** Transient lane inputs. A card never uses DOM attributes as its music state. */
export class MusicLaneStore {
  private readonly values = new Map<string, Readonly<MusicLaneView>>()
  private readonly listeners = new Map<string, Set<() => void>>()

  getSnapshot = (key: string): Readonly<MusicLaneView> => this.values.get(key) ?? EMPTY
  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (!group?.size) this.listeners.delete(key)
    }
  }

  set(key: string, patch: Partial<MusicLaneView>): void {
    const previous = this.getSnapshot(key)
    if (Object.entries(patch).every(([name, value]) => previous[name as keyof MusicLaneView] === value)) return
    this.values.set(key, Object.freeze({ ...previous, ...patch }))
    for (const listener of this.listeners.get(key) || []) listener()
  }

  reset(key: string): void {
    if (!this.values.delete(key)) return
    for (const listener of this.listeners.get(key) || []) listener()
  }

  retain(keys: Set<string>): void {
    for (const key of this.values.keys()) if (!keys.has(key)) this.reset(key)
  }

  clear(): void {
    for (const key of [...this.values.keys()]) this.reset(key)
  }
}

export const musicLaneStore = new MusicLaneStore()
