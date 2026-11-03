import type { RatingReply } from '../../shared/api/clipRatings'

/* Оценка момента 0–3 в карточке клипа (режим разработчика, клип без голоса
   сервиса): что выбрано, что сохранено на сервере и что сказать человеку.

   Ключ — момент и версия, а не карточка: тот же момент может стоять в обоих
   топах (две карточки, один кандидат), оценка у них общая, и выбор обязан
   встать в обеих. Тексты — у карточки (ClipRating), здесь только исход. */

export type RatingPhase = 'idle' | 'saving' | 'saved' | 'failed' | 'norun'

export interface RatingState {
  /** Какая кнопка отмечена; null — никакая. */
  chosen: string | null
  /** Что последним подтвердил сервер; к нему выбор возвращается после отказа. */
  saved: string | null
  phase: RatingPhase
  /** Причина отказа — для подсказки у сообщения. */
  reason: string
}

export interface ClipRatingDeps {
  /** Запуск страницы (run_id); пусто — оценку не к чему привязать. */
  runId(): string
  save(runId: string, candidate: string, version: string, value: string): Promise<RatingReply>
  /** Оценка сохранена: карточки этого момента помечаются тронутыми и переживут пересборку. */
  touched(candidate: string, version: string): void
}

export const NO_RATING: RatingState = Object.freeze({ chosen: null, saved: null, phase: 'idle', reason: '' })

const keyOf = (candidate: string, version: string) => candidate + '\u0000' + version

export function createClipRatings(deps: ClipRatingDeps) {
  let states = new Map<string, RatingState>()
  // Новый прогон — новые оценки: ответ, пришедший после смены, никуда не пишется.
  let generation = 0
  const listeners = new Set<() => void>()
  const put = (key: string, next: Partial<RatingState>) => {
    states.set(key, { ...(states.get(key) || NO_RATING), ...next })
    listeners.forEach((listener) => listener())
  }
  return {
    get(candidate: string, version: string): RatingState {
      return states.get(keyOf(candidate, version)) || NO_RATING
    },
    async rate(candidate: string, version: string, value: string): Promise<void> {
      const key = keyOf(candidate, version)
      const current = states.get(key) || NO_RATING
      if (current.phase === 'saving') return
      const runId = deps.runId()
      if (!runId) {
        put(key, { phase: 'norun' })
        return
      }
      const mine = generation
      put(key, { chosen: value, phase: 'saving' })
      const reply = await deps.save(runId, candidate, version, value)
      if (mine !== generation) return
      if (reply.kind === 'saved') {
        deps.touched(candidate, version)
        put(key, { chosen: value, saved: value, phase: 'saved', reason: '' })
      } else {
        // Запрос не дошёл — значит и выбор не состоялся: на кнопках остаётся то,
        // что есть на сервере, а не оценка, которой там нет.
        const saved = (states.get(key) || NO_RATING).saved
        put(key, { chosen: saved, phase: 'failed', reason: reply.reason })
      }
    },
    reset() {
      generation += 1
      if (!states.size) return
      states = new Map()
      listeners.forEach((listener) => listener())
    },
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
  }
}

export type ClipRatings = ReturnType<typeof createClipRatings>
