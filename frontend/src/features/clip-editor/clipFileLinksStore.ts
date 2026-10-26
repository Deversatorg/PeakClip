/** URLs for the active file of each clip. React and legacy share this snapshot;
 * data attributes on the title input remain a projection for old handlers. */
export interface ClipFileLinks {
  wideUrl: string
  originalUrl: string
  verticalUrl: string
  subtitleUrl: string
}

const EMPTY: Readonly<ClipFileLinks> = Object.freeze({
  wideUrl: '', originalUrl: '', verticalUrl: '', subtitleUrl: '',
})

export class ClipFileLinksStore {
  private readonly links = new Map<string, Readonly<ClipFileLinks>>()
  private readonly listeners = new Map<string, Set<() => void>>()

  get(key: string): Readonly<ClipFileLinks> | undefined {
    return this.links.get(key)
  }

  getSnapshot = (key: string): Readonly<ClipFileLinks> => this.links.get(key) ?? EMPTY

  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (group?.size === 0) this.listeners.delete(key)
    }
  }

  /** A retained card keeps its selected version across later server lists. */
  ensure(key: string, seed: ClipFileLinks): Readonly<ClipFileLinks> {
    const existing = this.links.get(key)
    if (existing) return existing
    return this.patch(key, seed)
  }

  patch(key: string, change: Partial<ClipFileLinks>): Readonly<ClipFileLinks> {
    const previous = this.links.get(key)
    const next = Object.freeze({
      wideUrl: change.wideUrl ?? previous?.wideUrl ?? '',
      originalUrl: change.originalUrl ?? previous?.originalUrl ?? '',
      verticalUrl: change.verticalUrl ?? previous?.verticalUrl ?? '',
      subtitleUrl: change.subtitleUrl ?? previous?.subtitleUrl ?? '',
    })
    if (previous && previous.wideUrl === next.wideUrl && previous.originalUrl === next.originalUrl
      && previous.verticalUrl === next.verticalUrl && previous.subtitleUrl === next.subtitleUrl) return previous
    this.links.set(key, next)
    this.notify(key)
    return next
  }

  retain(keys: ReadonlySet<string>): void {
    for (const key of this.links.keys()) {
      if (!keys.has(key)) {
        this.links.delete(key)
        this.notify(key)
      }
    }
  }

  clearAll(): void {
    const keys = [...this.links.keys()]
    this.links.clear()
    keys.forEach(key => this.notify(key))
  }

  private notify(key: string): void {
    for (const listener of this.listeners.get(key) || []) listener()
  }
}

export const clipFileLinksStore = new ClipFileLinksStore()
