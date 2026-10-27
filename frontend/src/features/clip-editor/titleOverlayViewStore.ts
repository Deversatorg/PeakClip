export interface TitleOverlayView {
  readonly frameWidth: number | null
  readonly hidden: boolean
}

const EMPTY: TitleOverlayView = Object.freeze({ frameWidth: null, hidden: false })

/** Video time and measured width are browser inputs, not title style values. */
export class TitleOverlayViewStore {
  private readonly states = new Map<string, TitleOverlayView>()
  private readonly listeners = new Map<string, Set<() => void>>()

  getSnapshot = (key: string): TitleOverlayView => this.states.get(key) ?? EMPTY

  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group.delete(listener)
      if (group.size === 0) this.listeners.delete(key)
    }
  }

  setFrameWidth(key: string, frameWidth: number | null): void {
    const previous = this.getSnapshot(key)
    if (previous.frameWidth === frameWidth) return
    this.publish(key, { ...previous, frameWidth })
  }

  setHidden(key: string, hidden: boolean): void {
    const previous = this.getSnapshot(key)
    if (previous.hidden === hidden) return
    this.publish(key, { ...previous, hidden })
  }

  reset(key: string): void {
    if (!this.states.delete(key)) return
    this.notify(key)
  }

  retain(keys: ReadonlySet<string>): void {
    for (const key of this.states.keys()) if (!keys.has(key)) this.reset(key)
  }

  clearAll(): void {
    for (const key of [...this.states.keys()]) this.reset(key)
  }

  private publish(key: string, state: TitleOverlayView): void {
    this.states.set(key, Object.freeze(state))
    this.notify(key)
  }

  private notify(key: string): void {
    for (const listener of this.listeners.get(key) || []) listener()
  }
}

export const titleOverlayViewStore = new TitleOverlayViewStore()
