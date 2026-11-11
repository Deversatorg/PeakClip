export interface ClipMediaSnapshot {
  readonly src: string
  readonly fileId: string
  readonly resume: boolean
  readonly token: number
}

/** The active file may change after the card mounts (burn, version switch).
 * React owns the video source; the page only supplies the new file and clock. */
class ClipMediaStore {
  private readonly values = new Map<string, ClipMediaSnapshot>()
  private readonly listeners = new Map<string, Set<() => void>>()
  private token = 0

  getSnapshot = (key: string): ClipMediaSnapshot | null => this.values.get(key) ?? null
  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (!group?.size) this.listeners.delete(key)
    }
  }
  set(key: string, src: string, fileId: string, resume: boolean): void {
    this.values.set(key, Object.freeze({ src, fileId, resume, token: ++this.token }))
    this.listeners.get(key)?.forEach(listener => listener())
  }
  delete(key: string): void {
    if (!this.values.delete(key)) return
    this.listeners.get(key)?.forEach(listener => listener())
  }
}

export const clipMediaStore = new ClipMediaStore()
