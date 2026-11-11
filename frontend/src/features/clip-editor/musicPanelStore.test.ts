// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { MusicPanelStore } from './musicPanelStore'

it('what plays and where; an unknown mode is silence; the same news is not news', () => {
  const store = new MusicPanelStore()
  const listener = vi.fn()
  store.subscribe(listener)
  expect(store.getSnapshot()).toEqual({ mode: null, key: null, trackId: null, burn: null })
  store.setPlaying('try', 'k', 't1')
  store.setPlaying('try', 'k', 't1')
  expect([store.getSnapshot(), listener.mock.calls.length])
    .toEqual([{ mode: 'try', key: 'k', trackId: 't1', burn: null }, 1])
  store.setPlaying('listen', 'k', 't2')
  store.setPlaying('solo', 'j', 't2')
  expect(store.getSnapshot()).toMatchObject({ mode: 'solo', key: 'j', trackId: 't2' })
  store.setPlaying('odd', 'k', 't1')
  expect(store.getSnapshot(), 'stopped or unknown — nothing plays anywhere')
    .toMatchObject({ mode: null, key: null, trackId: null })
  expect(listener).toHaveBeenCalledTimes(4)
})

it('the server burn flag is kept apart from what plays', () => {
  const store = new MusicPanelStore()
  const listener = vi.fn()
  store.subscribe(listener)
  store.setPlaying('try', 'k', 't1')
  store.setBurn(true)
  store.setBurn(true)
  expect([store.getSnapshot(), listener.mock.calls.length]).toEqual([{ mode: 'try', key: 'k', trackId: 't1', burn: true }, 2])
  store.setPlaying(null, null, null)
  expect(store.getSnapshot().burn).toBe(true)
  store.setBurn(false)
  expect(store.getSnapshot().burn).toBe(false)
})
