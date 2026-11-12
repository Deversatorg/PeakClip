// @vitest-environment node
import { beforeEach, expect, it } from 'vitest'
import { createBatchBurnStore, NOTHING_MS, RESULT_MS, type BatchBurnStore } from './batchBurnStore'

// Кнопка «Вшить во все клипы»: взвести, отменить, подтвердить, ход и итог.
// Разметка — BurnAllButton.test.tsx; на странице — test_title_burn_browser.cjs.

let timers: { fn: () => void, ms: number, cancelled: boolean }[]
let store: BatchBurnStore
let burns: number

beforeEach(() => {
  timers = []
  burns = 0
  store = createBatchBurnStore({
    later: (fn, ms) => timers.push({ fn, ms, cancelled: false }) - 1,
    cancel: id => { timers[id as number]!.cancelled = true },
  })
  store.setPort({ burnAll: () => { burns++ } })
})

const fire = () => timers.filter(t => !t.cancelled).forEach(t => { t.cancelled = true; t.fn() })

it('the first click asks, cancel takes it back, the second click starts the batch', () => {
  store.confirm()
  expect(burns, 'nothing armed — nothing to confirm').toBe(0)
  store.arm()
  expect(store.getSnapshot()).toEqual({ armed: true, running: false, text: null, success: false })
  store.disarm()
  expect(store.getSnapshot().armed).toBe(false)
  store.arm()
  store.confirm()
  expect(burns).toBe(1)
  expect(store.getSnapshot().armed).toBe(false)
})

it('a running batch counts, cannot be armed, and leaves its result for a while', () => {
  store.start('Вшиваю (0/2)…')
  store.arm()
  expect(store.getSnapshot()).toEqual({ armed: false, running: true, text: 'Вшиваю (0/2)…', success: false })
  store.progress('Вшиваю (1/2)…')
  expect(store.getSnapshot().text).toBe('Вшиваю (1/2)…')
  store.finish('✓ Вшито во все клипы (2)', true)
  expect(store.getSnapshot()).toEqual({ armed: false, running: false, text: '✓ Вшито во все клипы (2)', success: true })
  store.progress('late')
  expect(store.getSnapshot().text, 'progress after the end is ignored').toBe('✓ Вшито во все клипы (2)')
  expect(timers.at(-1)!.ms).toBe(RESULT_MS)
  fire()
  expect(store.getSnapshot()).toEqual({ armed: false, running: false, text: null, success: false })
})

it('nothing to burn is said for a shorter while; arming over a shown result clears it', () => {
  store.nothing('Во всех клипах всё вшито')
  expect(store.getSnapshot()).toMatchObject({ text: 'Во всех клипах всё вшито', success: false })
  expect(timers.at(-1)!.ms).toBe(NOTHING_MS)
  store.arm()
  expect(store.getSnapshot()).toMatchObject({ armed: true, text: null })
  expect(timers.at(-1)!.cancelled, 'the old result will not overwrite the question').toBe(true)
  store.finish('Вшито 1 из 2 (1 с ошибкой)', false)
  store.finish('✓ Вшито во все клипы (1)', true)
  expect(timers.filter(t => !t.cancelled)).toHaveLength(1)
})

it('a new run drops whatever the batch showed', () => {
  const seen: unknown[] = []
  store.subscribe(() => seen.push(store.getSnapshot()))
  store.reset()
  expect(seen, 'already idle — nothing to tell').toEqual([])
  store.start('Вшиваю (0/3)…')
  store.reset()
  expect(store.getSnapshot()).toEqual({ armed: false, running: false, text: null, success: false })
  store.setPort(null)
  store.arm()
  store.confirm()
  expect(burns).toBe(0)
})

it('a page lets go only of its own port: a late release keeps the next page answering', () => {
  const next = { burnAll: () => { burns += 10 } }
  const gone = { burnAll: () => { burns += 100 } }
  store.setPort(next)
  store.releasePort(gone)
  store.arm()
  store.confirm()
  expect(burns).toBe(10)
  store.releasePort(next)
  store.arm()
  store.confirm()
  expect(burns, 'released — nobody burns').toBe(10)
})
