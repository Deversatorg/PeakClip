/** One music choice per clip. The map keeps the same pick objects while the
 * editor changes their fragment or volume, and can be shared with React. */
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
export const musicPicks = new Map<string, MusicPick>()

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
