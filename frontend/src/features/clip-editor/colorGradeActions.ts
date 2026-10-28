import { previewFilter } from '../../colorGrade'
import type { ColorGrade, ColorGradeStore } from './colorGradeStore'

type GradeStore = Pick<ColorGradeStore, 'get' | 'set' | 'change' | 'reset'>
type Knob = 'brightness' | 'contrast' | 'saturation' | 'gamma'

/** A knob further than 0.001 from these values counts as an edit. */
export const NEUTRAL_GRADE: Record<Knob, number> = { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }

/** Page effects of a color edit. The actions own the store writes and their
 * order; the page marks the cards and refreshes what it still draws itself. */
export interface ColorCardEffects<Card> {
  keyOf(card: Card): string | undefined
  twins(card: Card): Card[]
  touch(card: Card): void
  /** The edited card after its own grade changed. */
  syncCard(card: Card): void
  /** A paired card after the grade was copied to it. */
  syncTwin(twin: Card): void
}

/** The chat and ML cards of one clip share a grade. */
export function copyColorToTwins<Card>(
  store: GradeStore, card: Card, values: Readonly<ColorGrade> | undefined, effects: ColorCardEffects<Card>,
): void {
  effects.twins(card).forEach(twin => {
    effects.touch(twin)
    const key = effects.keyOf(twin)
    if (key) store.set(key, values as ColorGrade)
    effects.syncTwin(twin)
  })
}

export function changeCardColor<Card>(
  store: GradeStore, card: Card | null | undefined, name: string, value: unknown,
  effects: ColorCardEffects<Card>,
): void {
  const key = card == null ? undefined : effects.keyOf(card)
  const values = key && store.get(key)
  if (!card || !key || !values) return
  store.change(key, name, value)
  const next = store.get(key)
  effects.touch(card)
  effects.syncCard(card)
  copyColorToTwins(store, card, next, effects)
}

/** Defaults are read after the card's grade, as before the move. */
export function resetCardColor<Card>(
  store: GradeStore, card: Card | null | undefined, defaults: () => ColorGrade | null | undefined,
  effects: ColorCardEffects<Card>,
): void {
  const key = card == null ? undefined : effects.keyOf(card)
  const values = key && store.get(key)
  const fresh = defaults()
  if (!card || !key || !values || !fresh) return
  store.reset(key, fresh)
  const next = store.get(key)
  effects.touch(card)
  effects.syncCard(card)
  copyColorToTwins(store, card, next, effects)
}

/** Tab button summary: which knobs moved, and a strip previewing the grade. */
export function colorTabSummary(
  values: Readonly<ColorGrade>, names: Record<Knob, string>,
): { value: string, style: string, on: boolean } {
  const changed = (Object.keys(NEUTRAL_GRADE) as Knob[])
    .filter(name => Math.abs(Number(values[name]) - NEUTRAL_GRADE[name]) > 0.001)
  return {
    value: changed.map(name => names[name]).join(', '),
    style: `filter:${previewFilter(values)}`,
    on: changed.length > 0,
  }
}
