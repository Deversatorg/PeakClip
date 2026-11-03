// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { TitleStyleMetaStore } from './titleStyleMetaStore'

it('settled after an answer, also an empty one; a reload keeps the old answer until the new one', () => {
  const store = new TitleStyleMetaStore()
  const listener = vi.fn()
  store.subscribe(listener)
  expect([store.getSnapshot(), store.getSettled()]).toEqual([null, false])
  store.begin()
  expect(listener).not.toHaveBeenCalled()
  store.set(null)
  expect([store.getSnapshot(), store.getSettled(), listener.mock.calls.length]).toEqual([null, true, 1])
  store.set(null)
  expect(listener, 'the same answer again is not news').toHaveBeenCalledTimes(1)
  const meta = { bounds: {} }
  store.set(meta)
  store.begin()
  expect([store.getSnapshot(), store.getSettled(), listener.mock.calls.length]).toEqual([meta, false, 3])
  store.set(meta)
  expect([store.getSettled(), listener.mock.calls.length]).toEqual([true, 4])
})
