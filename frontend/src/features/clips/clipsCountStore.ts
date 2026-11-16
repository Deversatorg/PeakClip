/* Число готовых клипов в шапке раздела (порция 6.6в; раньше legacy.js писал
   его в #clipsCount сам — setClipsCount). Живёт и пока нарезка идёт: клипы
   приходят по одному, и число каждый раз коротко подпрыгивает (.is-bump) —
   видно, что работа движется. Пустая строка — числа нет вовсе.

   bump растёт при каждой смене непустого числа: компонент перерисовывает
   узел с новым ключом, и анимация начинается заново (раньше — снять класс,
   заставить браузер пересчитать, поставить снова). */

export interface ClipsCountSnapshot {
  readonly text: string
  /** 0 — без прыжка; иначе номер прыжка. */
  readonly bump: number
}

const EMPTY: ClipsCountSnapshot = Object.freeze({ text: '', bump: 0 })

export function createClipsCountStore() {
  let snapshot = EMPTY
  let bumps = 0
  const listeners = new Set<() => void>()

  return {
    getSnapshot: (): ClipsCountSnapshot => snapshot,
    subscribe(listener: () => void): () => void {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    /** null — числа нет вовсе. То же число — ни перерисовки, ни прыжка. */
    set(n: number | null): void {
      const text = n === null ? '' : String(n)
      if (snapshot.text === text) return
      snapshot = Object.freeze({ text, bump: text ? ++bumps : 0 })
      for (const listener of listeners) listener()
    },
  }
}

export type ClipsCountStore = ReturnType<typeof createClipsCountStore>

export const clipsCountStore = createClipsCountStore()
