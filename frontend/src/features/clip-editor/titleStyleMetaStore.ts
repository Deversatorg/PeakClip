/** The editor's metadata arrives independently of clip cards and their video nodes. */
export class TitleStyleMetaStore {
  private value: object | null = null
  // Загрузка закончилась (успехом или нет): без настроек панель заголовка
  // объясняет, что они не загрузились, а пока грузятся — молчит.
  private settled = false
  private readonly listeners = new Set<() => void>()

  getSnapshot = (): object | null => this.value

  getSettled = (): boolean => this.settled

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => { this.listeners.delete(listener) }
  }

  /** Страница снова грузит метаданные: прежний ответ остаётся, итога пока нет. */
  begin(): void {
    if (!this.settled) return
    this.settled = false
    this.notify()
  }

  set(meta: object | null): void {
    if (this.value === meta && this.settled) return
    this.value = meta
    this.settled = true
    this.notify()
  }

  private notify(): void {
    for (const listener of this.listeners) listener()
  }
}

export const titleStyleMetaStore = new TitleStyleMetaStore()
