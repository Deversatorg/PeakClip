/* Кнопка «Вернуть исходное видео» каждой карточки (порция 5.6.3).

   Видна, когда у клипа есть исходник v1 и активна другая версия. Возврат
   заменяет файл, как прожиг, и подтверждается так же: первый щелчок взводит
   («Вернуть? Вшитый заголовок пропадёт…»), второй возвращает. Пока ждём
   сервер — «Возвращаю…», кнопка выключена. */

export interface RestoreSnapshot {
  readonly visible: boolean
  readonly armed: boolean
  readonly busy: boolean
}

const HIDDEN: RestoreSnapshot = Object.freeze({ visible: false, armed: false, busy: false })

/** Видна ли кнопка по ответу сервера: поле restorable, а без него — версии из ответа. */
export function restorableOf(data: { restorable?: unknown, active_version?: unknown, version_id?: unknown,
  versions?: unknown }): boolean {
  const active = data.active_version || data.version_id
  const original = Array.isArray(data.versions)
    && data.versions.some(version => (version?.version_id || version?.id) === 'v1')
  return typeof data.restorable === 'boolean' ? data.restorable : original && active !== 'v1'
}

export class RestoreStore {
  private readonly states = new Map<string, RestoreSnapshot>()
  private readonly listeners = new Map<string, Set<() => void>>()

  getSnapshot = (key: string): RestoreSnapshot => this.states.get(key) ?? HIDDEN

  subscribe = (key: string, listener: () => void): (() => void) => {
    let group = this.listeners.get(key)
    if (!group) this.listeners.set(key, group = new Set())
    group.add(listener)
    return () => {
      group?.delete(listener)
      if (group?.size === 0) this.listeners.delete(key)
    }
  }

  /** Новая карточка клипа — свежий снимок сервера: видна, как он сказал. */
  reset(key: string, visible: boolean): void {
    this.put(key, { visible, armed: false, busy: false })
  }

  /** Версия сменилась: видимость по ответу, взведённый вопрос снимается. */
  setVisible(key: string, visible: boolean): void {
    this.put(key, { ...this.getSnapshot(key), visible, armed: false })
  }

  arm(key: string): void {
    const current = this.getSnapshot(key)
    if (!current.armed && !current.busy) this.put(key, { ...current, armed: true })
  }

  setBusy(key: string, busy: boolean): void {
    this.put(key, { ...this.getSnapshot(key), busy })
  }

  /** Возврат кончился: кнопка снова обычная. */
  idle(key: string): void {
    this.put(key, { ...this.getSnapshot(key), armed: false, busy: false })
  }

  clear(): void {
    const keys = [...this.states.keys()]
    this.states.clear()
    keys.forEach(key => this.notify(key))
  }

  private put(key: string, next: RestoreSnapshot): void {
    const current = this.states.get(key)
    if (current && current.visible === next.visible && current.armed === next.armed && current.busy === next.busy) return
    this.states.set(key, Object.freeze(next))
    this.notify(key)
  }

  private notify(key: string): void {
    for (const listener of this.listeners.get(key) || []) listener()
  }
}

export const restoreStore = new RestoreStore()
