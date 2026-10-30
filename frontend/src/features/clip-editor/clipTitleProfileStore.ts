/** The title profile selected for a card's current file. The title input's
 * data-style attribute is only a projection for remaining legacy handlers. */
export class ClipTitleProfileStore {
  private readonly profiles = new Map<string, string>()
  private readonly listeners = new Map<string, Set<() => void>>()

  getSnapshot = (key: string): string => this.profiles.get(key) ?? ''

  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (group?.size === 0) this.listeners.delete(key)
    }
  }

  /** A retained card keeps the profile it was rendered with. */
  ensure(key: string, profile: string): string {
    return this.profiles.has(key) ? this.getSnapshot(key) : this.set(key, profile)
  }

  /** A fresh card replaces any entry left by an older card with the same key. */
  set(key: string, profile: string): string {
    if (this.profiles.get(key) === profile) return profile
    this.profiles.set(key, profile)
    this.notify(key)
    return profile
  }

  retain(keys: ReadonlySet<string>): void {
    for (const key of this.profiles.keys()) {
      if (!keys.has(key)) {
        this.profiles.delete(key)
        this.notify(key)
      }
    }
  }

  clearAll(): void {
    const keys = [...this.profiles.keys()]
    this.profiles.clear()
    keys.forEach(key => this.notify(key))
  }

  private notify(key: string): void {
    for (const listener of this.listeners.get(key) || []) listener()
  }
}

export const clipTitleProfileStore = new ClipTitleProfileStore()
