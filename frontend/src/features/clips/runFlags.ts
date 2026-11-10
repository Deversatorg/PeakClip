/* Что прогон сказал о своём наборе клипов, когда закончился (порция 6.3).
   Читают правила набора (clipRules через runRules страницы): что можно
   удалять, дорезать и заменять. Новый запуск начинает с открытого набора. */

export interface RunFlags {
  /** Прогон закончен — набор больше не пополняется. */
  readonly settled: boolean
  /** Слепое сравнение: оценка идёт по всему набору, удалять нельзя. */
  readonly comparison: boolean
  /** «Подряд»: части не заменяются, дорезаются следующие. */
  readonly sequential: boolean
  /** Готовый Twitch Clip: клип один, дорезать и заменить нечем. */
  readonly single: boolean
  /** Два топа: набор только уменьшается. */
  readonly union: boolean
}

export interface SettledRun {
  comparison?: unknown
  sequential?: unknown
  single_clip?: unknown
  ranking_groups?: { mode?: unknown } | null
}

const OPEN: RunFlags = Object.freeze({ settled: false, comparison: false, sequential: false, single: false, union: false })

export function runFlagsOf(data: SettledRun | null | undefined): RunFlags {
  return Object.freeze({
    settled: true,
    comparison: !!(data && data.comparison),
    sequential: !!(data && data.sequential),
    single: !!(data && data.single_clip),
    union: !!(data && data.ranking_groups && data.ranking_groups.mode === 'chat_ml_union'),
  })
}

export function createRunFlags() {
  let flags = OPEN
  return {
    get settled(): boolean { return flags.settled },
    get comparison(): boolean { return flags.comparison },
    get sequential(): boolean { return flags.sequential },
    get single(): boolean { return flags.single },
    get union(): boolean { return flags.union },
    getSnapshot: (): RunFlags => flags,
    /** Прогон закончился любым исходом. */
    settle(data: SettledRun | null | undefined): void { flags = runFlagsOf(data) },
    /** Новый запуск: набор пополняется до самого конца. */
    reset(): void { flags = OPEN },
  }
}

export type RunFlagsStore = ReturnType<typeof createRunFlags>
