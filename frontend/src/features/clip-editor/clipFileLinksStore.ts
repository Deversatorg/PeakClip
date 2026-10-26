/** URLs for the active file of each clip. React and legacy share this snapshot;
 * data attributes on the title input remain a projection for old handlers. */
export interface ClipFileLinks {
  wideUrl: string
  originalUrl: string
  verticalUrl: string
  subtitleUrl: string
}

export class ClipFileLinksStore {
  private readonly links = new Map<string, Readonly<ClipFileLinks>>()

  get(key: string): Readonly<ClipFileLinks> | undefined {
    return this.links.get(key)
  }

  /** A later server list must not replace the version selected in the editor. */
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
    this.links.set(key, next)
    return next
  }

  clearAll(): void { this.links.clear() }
}

export const clipFileLinksStore = new ClipFileLinksStore()
