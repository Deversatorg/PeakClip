import { expect, it, vi } from 'vitest'
import { ColorPreviewStore } from './colorPreviewStore'

it('publishes stable baked-color and clean-master snapshots by card key', () => {
  const store = new ColorPreviewStore()
  const listener = vi.fn()
  const stop = store.subscribe('clip', listener)
  const empty = store.getSnapshot('clip')
  expect(store.getSnapshot('clip')).toBe(empty)
  store.set('clip', { bakedGrade: '{"brightness":0.3}', cleanBase: false })
  const first = store.getSnapshot('clip')
  expect(listener).toHaveBeenCalledOnce()
  store.setCleanBase('clip', false)
  expect(store.getSnapshot('clip')).toBe(first)
  expect(listener).toHaveBeenCalledOnce()
  store.setCleanBase('clip', true)
  expect(store.getSnapshot('clip').cleanBase).toBe(true)
  store.setBaked('clip', null)
  expect(store.getSnapshot('clip').bakedGrade).toBeNull()
  store.retain(new Set())
  expect(store.getSnapshot('clip')).toBe(empty)
  stop()
})
