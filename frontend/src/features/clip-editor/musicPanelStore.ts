/* Что панели «Музыка» знают о странице целиком (порция 5.6.5в): какой звук
   сейчас играет — трек из каталога («Слушать»), примерка на клип или фрагмент
   отдельно — и разрешает ли сервер вшивать трек в MP4. Плеер один на окно
   (MusicPlaybackAdapter в musicPageActions); страница сообщает сюда его состояние,
   когда оно меняется, а каталог и кнопки выбора подписаны на хранилище. */

export type MusicMode = 'listen' | 'try' | 'solo'

export interface MusicPanelSnapshot {
  readonly mode: MusicMode | null
  /** Карточка, на которой играет звук. */
  readonly key: string | null
  readonly trackId: string | null
  /** Флаг сервера: null — ещё не знаем (чарт не загружен). */
  readonly burn: boolean | null
}

const IDLE: MusicPanelSnapshot = Object.freeze({ mode: null, key: null, trackId: null, burn: null })

export class MusicPanelStore {
  private snapshot: MusicPanelSnapshot = IDLE
  private readonly listeners = new Set<() => void>()

  getSnapshot = (): MusicPanelSnapshot => this.snapshot

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => { this.listeners.delete(listener) }
  }

  setPlaying(mode: string | null, key: string | null, trackId: string | null): void {
    const known = mode === 'listen' || mode === 'try' || mode === 'solo' ? mode : null
    this.put({ ...this.snapshot, mode: known, key: known ? key : null, trackId: known ? trackId : null })
  }

  setBurn(burn: boolean | null): void {
    this.put({ ...this.snapshot, burn })
  }

  private put(next: MusicPanelSnapshot): void {
    const now = this.snapshot
    if (now.mode === next.mode && now.key === next.key && now.trackId === next.trackId && now.burn === next.burn) return
    this.snapshot = Object.freeze(next)
    for (const listener of this.listeners) listener()
  }
}

export const musicPanelStore = new MusicPanelStore()
