/** Whether the editor currently shows the composite preview for a card. The
 * pick itself lives in footageSelectionStore; this is only its visible view. */
class FootageCanvasStore {
  private readonly visible = new Map<string, boolean>()
  private readonly listeners = new Map<string, Set<() => void>>()

  getSnapshot = (key: string): boolean => this.visible.get(key) ?? false
  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (!group?.size) this.listeners.delete(key)
    }
  }
  set(key: string, show: boolean): void {
    if (this.getSnapshot(key) === show) return
    if (show) this.visible.set(key, true)
    else this.visible.delete(key)
    this.listeners.get(key)?.forEach(listener => listener())
  }
  delete(key: string): void { this.set(key, false) }
}

export const footageCanvasStore = new FootageCanvasStore()
