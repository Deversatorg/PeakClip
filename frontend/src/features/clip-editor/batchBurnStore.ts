/* Кнопка «Вшить во все клипы» в шапке колоды (порция 5.6.2).

   Прожиг заменяет файлы, и между намерением и записью стоит явный шаг: первый
   щелчок взводит подтверждение, соседняя «Отмена» его снимает. Пока идёт пакет,
   кнопка выключена и считает клипы; итог висит на ней несколько секунд. Сам
   пакет — exportActions.burnAllCards: он же идёт и из меню карточки. */

export interface BatchBurnSnapshot {
  readonly armed: boolean
  readonly running: boolean
  /** Ход, итог или «нечего вшивать»; null — обычная подпись кнопки. */
  readonly text: string | null
  /** Итог без ошибок — кнопка зелёная. */
  readonly success: boolean
}

export interface BatchBurnPort {
  burnAll(): void
}

export interface BatchBurnTimers {
  later(fn: () => void, ms: number): unknown
  cancel(id: unknown): void
}

const realTimers: BatchBurnTimers = {
  later: (fn, ms) => setTimeout(fn, ms),
  cancel: id => clearTimeout(id as ReturnType<typeof setTimeout>),
}

const IDLE: BatchBurnSnapshot = Object.freeze({ armed: false, running: false, text: null, success: false })

/** Сколько висит итог пакета и «нечего вшивать». */
export const RESULT_MS = 4500
export const NOTHING_MS = 3000

export function createBatchBurnStore(timers: BatchBurnTimers = realTimers) {
  let state = IDLE
  let port: BatchBurnPort | null = null
  let flash: unknown = null
  let stateOwner: object | null = null
  const listeners = new Set<() => void>()
  const put = (next: Partial<BatchBurnSnapshot>) => {
    state = Object.freeze({ ...state, ...next })
    listeners.forEach(listener => listener())
  }
  const unflash = () => {
    if (flash !== null) timers.cancel(flash)
    flash = null
  }
  const show = (text: string, success: boolean, ms: number) => {
    unflash()
    put({ running: false, text, success })
    flash = timers.later(() => { flash = null; put({ text: null, success: false }) }, ms)
  }
  return {
    getSnapshot: () => state,
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    setPort(next: BatchBurnPort | null) { port = next },
    /** Снятая страница отпускает свой порт. Порт следующей страницы остаётся. */
    releasePort(owner: BatchBurnPort) { if (port === owner) port = null },
    /** Первый щелчок: спросить «точно?». Висящий итог уступает вопросу. */
    arm() {
      if (state.running || state.armed) return
      unflash()
      put({ armed: true, text: null, success: false })
    },
    disarm() {
      if (state.armed) put({ armed: false })
    },
    /** Второй щелчок: подтверждено — пакет пошёл. */
    confirm() {
      if (!state.armed || state.running) return
      put({ armed: false })
      port?.burnAll()
    },
    start(text: string, owner?: object) {
      stateOwner = owner ?? null
      unflash()
      put({ armed: false, running: true, text, success: false })
    },
    progress(text: string, owner?: object) {
      if (owner && stateOwner !== owner) return
      if (state.running) put({ text })
    },
    finish(text: string, success: boolean, owner?: object) {
      if (owner && stateOwner !== owner) return
      show(text, success, RESULT_MS)
    },
    nothing(text: string, owner?: object) {
      stateOwner = owner ?? null
      show(text, false, NOTHING_MS)
    },
    /** Новый прогон: пакет прошлого прогона больше ничего не держит. */
    reset(owner?: object) {
      if (owner && stateOwner !== owner) return
      stateOwner = null
      unflash()
      if (state !== IDLE) { state = IDLE; listeners.forEach(listener => listener()) }
    },
  }
}

export type BatchBurnStore = ReturnType<typeof createBatchBurnStore>

/** Одна кнопка на страницу: шапка колоды и меню карточки говорят с ней. */
export const batchBurnStore = createBatchBurnStore()
