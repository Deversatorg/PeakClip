import type { VerdictFact } from './verdict'

/* Итог прогона над колодой (порция 6.6в; раньше legacy.js рисовал его в узел
   #clipsVerdict формы через verdictHost). Пустой список — итога нет: пока
   нарезка идёт или клипов не осталось. */

const NONE: readonly VerdictFact[] = Object.freeze([])

export function createVerdictStore() {
  let facts = NONE
  const listeners = new Set<() => void>()
  return {
    getSnapshot: (): readonly VerdictFact[] => facts,
    subscribe(listener: () => void): () => void {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    set(next: readonly VerdictFact[]): void {
      const value = next.length ? Object.freeze([...next]) : NONE
      if (value === facts) return
      facts = value
      for (const listener of listeners) listener()
    },
  }
}

export type VerdictStore = ReturnType<typeof createVerdictStore>

export const verdictStore = createVerdictStore()
