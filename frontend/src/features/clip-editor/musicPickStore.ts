/** One music choice per clip. Legacy may edit a pick before saving it again;
 * React observes a separate immutable snapshot on each save. */
export interface MusicPick {
  id: string
  artist: string
  title: string
  tiktok?: string
  preview?: string
  volume: number
  clipVolume: number
  source?: string
  duration?: number
  start?: number
  length?: number
  offset?: number
  burn?: boolean
}

export interface MusicPickMemory {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
  removeItem(key: string): void
}

export const MUSIC_DEFAULTS = { volume: 0.6, clipVolume: 1 }

export class MusicPickStore {
  private readonly values = new Map<string, MusicPick>()
  private readonly snapshots = new Map<string, Readonly<MusicPick>>()
  private readonly listeners = new Map<string, Set<() => void>>()

  get(key: string): MusicPick | undefined { return this.values.get(key) }
  has(key: string): boolean { return this.values.has(key) }
  getSnapshot = (key: string): Readonly<MusicPick> | null => this.snapshots.get(key) ?? null

  set(key: string, pick: MusicPick): void {
    this.values.set(key, pick)
    this.snapshots.set(key, Object.freeze({ ...pick }))
    this.notify(key)
  }

  delete(key: string): boolean {
    const deleted = this.values.delete(key)
    this.snapshots.delete(key)
    if (deleted) this.notify(key)
    return deleted
  }

  clear(): void {
    const keys = new Set([...this.values.keys(), ...this.listeners.keys()])
    this.values.clear()
    this.snapshots.clear()
    for (const key of keys) this.notify(key)
  }

  refreshPreview(trackId: string, preview: string): void {
    for (const [key, pick] of this.values) {
      if (pick.id !== trackId) continue
      pick.preview = preview
      this.set(key, pick)
    }
  }

  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (group?.size === 0) this.listeners.delete(key)
    }
  }

  private notify(key: string): void {
    for (const listener of this.listeners.get(key) || []) listener()
  }
}

export const musicPicks = new MusicPickStore()

export function musicStoreKey(
  runId: string | null | undefined,
  candidate: string | null | undefined,
  domKey: string,
): string {
  return `peakclip:music:${runId || ''}:${candidate || domKey}`
}

/** A saved selection remains usable after a reload or opening the same clip
 * from history. Existing records can lack the two volume fields. */
export function restoreMusicPick(
  memory: Pick<MusicPickMemory, 'getItem'>,
  domKey: string,
  runId: string | null | undefined,
  candidate: string | null | undefined,
): void {
  if (musicPicks.has(domKey)) return
  try {
    const saved = JSON.parse(memory.getItem(musicStoreKey(runId, candidate, domKey)) || 'null')
    if (saved && saved.artist && saved.title) musicPicks.set(domKey, { ...MUSIC_DEFAULTS, ...saved })
  } catch { /* private browsing or a malformed saved record: no selection */ }
}

/** Update the in-memory choice before UI synchronization. Persist separately
 * so the editor can preserve its existing map → download button → disk order. */
export function setMusicPick(domKey: string, pick: MusicPick | null): void {
  if (pick) musicPicks.set(domKey, pick)
  else musicPicks.delete(domKey)
}

export function persistMusicPick(
  memory: Pick<MusicPickMemory, 'setItem' | 'removeItem'>,
  runId: string | null | undefined,
  candidate: string | null | undefined,
  domKey: string,
  pick: MusicPick | null,
): void {
  const key = musicStoreKey(runId, candidate, domKey)
  try {
    if (pick) memory.setItem(key, JSON.stringify(pick))
    else memory.removeItem(key)
  } catch { /* private browsing: keep the selection for this page */ }
}
