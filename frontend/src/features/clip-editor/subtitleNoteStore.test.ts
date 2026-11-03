// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { SubtitleNoteStore } from './subtitleNoteStore'

it('a note per card; the same note again is not news; clearing tells each card', () => {
  const store = new SubtitleNoteStore()
  const mine = vi.fn()
  const other = vi.fn()
  const stop = store.subscribe('k', mine)
  store.subscribe('j', other)
  expect(store.getSnapshot('k')).toBe('')
  store.set('k', 'Речи нет')
  store.set('k', 'Речи нет')
  expect([store.getSnapshot('k'), mine.mock.calls.length, other.mock.calls.length]).toEqual(['Речи нет', 1, 0])
  store.set('j', 'x')
  store.clear()
  expect([store.getSnapshot('k'), store.getSnapshot('j'), mine.mock.calls.length, other.mock.calls.length])
    .toEqual(['', '', 2, 2])
  stop()
  store.set('k', 'снова')
  expect(mine).toHaveBeenCalledTimes(2)
  store.set('k', '')
  expect(store.getSnapshot('k')).toBe('')
})
