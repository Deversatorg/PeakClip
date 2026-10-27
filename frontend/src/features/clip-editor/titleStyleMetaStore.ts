/** The editor's metadata arrives independently of clip cards and their video nodes. */
export class TitleStyleMetaStore {
  private value: object | null = null
  private readonly listeners = new Set<() => void>()

  getSnapshot = (): object | null => this.value

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => { this.listeners.delete(listener) }
  }

  set(meta: object | null): void {
    if (this.value === meta) return
    this.value = meta
    for (const listener of this.listeners) listener()
  }
}

export const titleStyleMetaStore = new TitleStyleMetaStore()
