/** Title text of each clip card, the one that goes into the file. The title
 * input renders it; editorPageCards reads and writes it here instead of input.value. */
export class ClipTitleStore {
  private readonly titles = new Map<string, string>()
  private readonly listeners = new Map<string, Set<() => void>>()

  has(key: string): boolean { return this.titles.has(key) }

  getSnapshot = (key: string): string => this.titles.get(key) ?? ''

  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (group?.size === 0) this.listeners.delete(key)
    }
  }

  /** A retained card keeps the title typed into it across later server lists. */
  ensure(key: string, seed: string): string {
    if (!this.titles.has(key)) this.set(key, seed)
    return this.getSnapshot(key)
  }

  set(key: string, text: string): void {
    if (this.titles.get(key) === text) return
    this.titles.set(key, text)
    this.notify(key)
  }

  retain(keys: ReadonlySet<string>): void {
    for (const key of [...this.titles.keys()]) {
      if (!keys.has(key)) {
        this.titles.delete(key)
        this.notify(key)
      }
    }
  }

  clearAll(): void {
    const keys = [...this.titles.keys()]
    this.titles.clear()
    keys.forEach(key => this.notify(key))
  }

  private notify(key: string): void {
    for (const listener of this.listeners.get(key) || []) listener()
  }
}

export const clipTitleStore = new ClipTitleStore()
