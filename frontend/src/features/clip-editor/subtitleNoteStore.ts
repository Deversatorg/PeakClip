/* Подпись панели субтитров по карточке (порция 5.6.5б, раньше subtitleNotes в
   legacy.js): почему превью субтитров не видно — речи нет, исходник не
   открылся, кадр статичный. Пишет её сверка превью у открытой карточки. */
export class SubtitleNoteStore {
  private readonly notes = new Map<string, string>()
  private readonly listeners = new Map<string, Set<() => void>>()

  getSnapshot = (key: string): string => this.notes.get(key) ?? ''

  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (group?.size === 0) this.listeners.delete(key)
    }
  }

  set(key: string, note: string): void {
    if (this.getSnapshot(key) === note) return
    this.notes.set(key, note)
    this.notify(key)
  }

  clear(): void {
    const keys = [...this.notes.keys()]
    this.notes.clear()
    keys.forEach(key => this.notify(key))
  }

  private notify(key: string): void {
    for (const listener of this.listeners.get(key) || []) listener()
  }
}

export const subtitleNoteStore = new SubtitleNoteStore()
