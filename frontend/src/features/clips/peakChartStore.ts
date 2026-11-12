import type { Moment } from './peakChart'

/* Данные графика пиков (этап 5, порция 5.4б). Снимок задания приносит
   моменты, кривую и длину записи; legacy.js кладёт их сюда (пока результаты
   идут через него), а рисует PeaksIsland. Выбранный момент живёт здесь же:
   его переживает перерисовка, а новый прогон сбрасывает. */

export interface PeakSignal { duration: number; values: number[] }

/** Карточки клипов пока у legacy.js: есть ли клип момента и как его открыть. */
export interface PeakClipPort {
  hasClip(moment: Moment): boolean
  openClip(moment: Moment): void
}

export interface PeakChartState {
  moments: Moment[] | null
  signal: PeakSignal | null
  vodDuration: number
  /** Площадка прогона: у YouTube кривая — повторы, у остальных — чат. */
  source: string
  pinned: number | null
  /** Растёт, когда меняются карточки клипов: кнопке «Открыть клип» перечитать порт. */
  clips: number
}

const EMPTY: PeakChartState = { moments: null, signal: null, vodDuration: 0, source: '', pinned: null, clips: 0 }

export function selectedMoment(state: PeakChartState): number {
  return state.pinned != null && state.moments && state.moments[state.pinned] ? state.pinned : 0
}

export function createPeakChartStore() {
  let state = EMPTY
  let port: PeakClipPort | null = null
  const listeners = new Set<() => void>()
  const set = (patch: Partial<PeakChartState>) => {
    state = { ...state, ...patch }
    listeners.forEach(listener => listener())
  }
  return {
    getSnapshot: () => state,
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    /** Пустой список не стирает показанные моменты: опрос шлёт их не всегда. */
    setMoments(list: Moment[] | null | undefined) {
      if (!list || !list.length || list === state.moments) return
      set({ moments: list })
    },
    /* Кривая меняется раз за прогон: сравнения по длине и первому значению
       достаточно, а перерисовка на каждый опрос не нужна. */
    setSignal(signal: PeakSignal | null | undefined) {
      const current = state.signal
      const same = (!signal && !current) || (!!signal && !!current
        && signal.values.length === current.values.length
        && signal.duration === current.duration
        && signal.values[0] === current.values[0])
      if (same) return
      set({ signal: signal && signal.values && signal.values.length >= 2 ? signal : null })
    },
    setVodDuration(seconds: unknown) {
      const value = Number(seconds) || 0
      if (value !== state.vodDuration) set({ vodDuration: value })
    },
    /** Новый прогон: моменты, кривая и выбор — с чистого листа; длина записи остаётся до нового снимка. */
    reset(source = '') {
      set({ moments: null, signal: null, pinned: null, source })
    },
    pin(index: number) {
      if (index !== state.pinned) set({ pinned: index })
    },
    step(direction: number) {
      const list = state.moments
      if (!list || !list.length) return
      set({ pinned: Math.max(0, Math.min(list.length - 1, selectedMoment(state) + direction)) })
    },
    clipsChanged() { set({ clips: state.clips + 1 }) },
    setPort(next: PeakClipPort | null) {
      port = next
      set({ clips: state.clips + 1 })
    },
    /** Снятая страница отпускает свой порт. Порт следующей страницы остаётся. */
    releasePort(owner: PeakClipPort) {
      if (port !== owner) return
      port = null
      set({ clips: state.clips + 1 })
    },
    hasClip(index: number) {
      const moment = state.moments?.[index]
      return !!moment && !!port && port.hasClip(moment)
    },
    openClip(index: number) {
      const moment = state.moments?.[index]
      if (moment && port) port.openClip(moment)
    },
  }
}

export type PeakChartStore = ReturnType<typeof createPeakChartStore>
export const peakChartStore = createPeakChartStore()
