import { describe, expect, it } from 'vitest'
import {
  NEUTRAL_GRADE, changeCardColor, colorTabSummary, copyColorToTwins, resetCardColor,
  type ColorCardEffects,
} from './colorGradeActions'
import { ColorGradeStore } from './colorGradeStore'

interface Card { key?: string, twins?: Card[] }

function effects(log: string[]): ColorCardEffects<Card> {
  return {
    keyOf: card => card.key,
    twins: card => card.twins ?? [],
    touch: card => log.push(`touch ${card.key}`),
    syncCard: card => log.push(`card ${card.key}`),
    syncTwin: card => log.push(`twin ${card.key}`),
  }
}

const neutral = { ...NEUTRAL_GRADE }

describe('color grade actions', () => {
  it('changes the card, then copies the result to each twin in page order', () => {
    const store = new ColorGradeStore()
    const log: string[] = []
    const ml = { key: 'ml-c1' }
    const card = { key: 'chat-c1', twins: [ml, {}] }
    store.set('chat-c1', neutral)
    changeCardColor(store, card, 'brightness', 0.2, effects(log))
    expect(store.get('chat-c1')).toEqual({ ...neutral, brightness: 0.2 })
    expect(store.get('ml-c1')).toEqual({ ...neutral, brightness: 0.2 })
    expect(log).toEqual(['touch chat-c1', 'card chat-c1', 'touch ml-c1', 'twin ml-c1', 'touch undefined', 'twin undefined'])
  })

  it('leaves a card without a grade untouched', () => {
    const store = new ColorGradeStore()
    const log: string[] = []
    changeCardColor(store, { key: 'clip' }, 'brightness', 0.2, effects(log))
    changeCardColor(store, null, 'brightness', 0.2, effects(log))
    expect(store.get('clip')).toBeUndefined()
    expect(log).toEqual([])
  })

  it('resets to fresh defaults and reads them after the grade, even when the card has none', () => {
    const store = new ColorGradeStore()
    const log: string[] = []
    let asked = 0
    const defaults = () => { asked += 1; return { ...neutral, gamma: 1.2 } }
    resetCardColor(store, { key: 'clip' }, defaults, effects(log))
    expect(asked).toBe(1)
    expect(log).toEqual([])
    store.set('clip', { ...neutral, brightness: 0.4 })
    resetCardColor(store, { key: 'clip', twins: [{ key: 'ml-clip' }] }, defaults, effects(log))
    expect(store.get('clip')).toEqual({ ...neutral, gamma: 1.2 })
    expect(store.get('ml-clip')).toEqual({ ...neutral, gamma: 1.2 })
    expect(log).toEqual(['touch clip', 'card clip', 'touch ml-clip', 'twin ml-clip'])
  })

  it('keeps the grade when defaults are missing', () => {
    const store = new ColorGradeStore()
    store.set('clip', { ...neutral, brightness: 0.4 })
    resetCardColor(store, { key: 'clip' }, () => null, effects([]))
    expect(store.get('clip')).toEqual({ ...neutral, brightness: 0.4 })
  })

  it('copies a given grade to twins without touching the card itself', () => {
    const store = new ColorGradeStore()
    const log: string[] = []
    copyColorToTwins(store, { key: 'chat', twins: [{ key: 'ml' }] }, { brightness: 0.1 }, effects(log))
    expect(store.get('chat')).toBeUndefined()
    expect(store.get('ml')).toEqual({ brightness: 0.1 })
    expect(log).toEqual(['touch ml', 'twin ml'])
  })

  it('does not write a grade for a twin without a key', () => {
    const store = new ColorGradeStore()
    copyColorToTwins(store, { key: 'chat', twins: [{ key: '' }] }, { brightness: 0.1 }, effects([]))
    expect(store.get('')).toBeUndefined()
    expect(store.get('undefined')).toBeUndefined()
  })

  it('names the knobs that moved past the threshold', () => {
    const names = { brightness: 'B', contrast: 'C', saturation: 'S', gamma: 'G' }
    expect(colorTabSummary(neutral, names)).toMatchObject({ value: '', on: false })
    const moved = colorTabSummary({ ...neutral, brightness: 0.0005, contrast: 1.2, gamma: '0.8' }, names)
    expect(moved.value).toBe('C, G')
    expect(moved.on).toBe(true)
    expect(moved.style.startsWith('filter:')).toBe(true)
    // Порог — тысячная: сдвиг в пять тысячных уже правка.
    expect(colorTabSummary({ ...neutral, saturation: 1.005 }, names).value).toBe('S')
  })
})
