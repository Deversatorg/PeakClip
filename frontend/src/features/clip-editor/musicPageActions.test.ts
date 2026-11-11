import { afterEach, expect, it, vi } from 'vitest'
import { createMusicPageActions } from './musicPageActions.js'
import { musicPicks } from './musicPickStore'

afterEach(() => musicPicks.clear())

function setup(enabled: boolean) {
  const card = document.createElement('article')
  card.dataset.clipKey = 'clip-1'
  card.dataset.runId = 'run-1'
  card.dataset.candidate = 'candidate-1'
  const fetchJson = vi.fn(async () => ({ burn: true, full: false, tracks: [] }))
  const fragment = vi.fn(() => ({ start: 4, length: 6, offset: 2 }))
  const memory = { getItem: vi.fn(() => null), setItem: vi.fn(), removeItem: vi.fn() }
  const syncDownloadCta = vi.fn()
  const actions = createMusicPageActions({
    stageCard: () => card, withCard: (_key: string, action: (node: HTMLElement) => void) => action(card),
    syncDownloadCta, currentTr: () => ({}), t: (_tr: object, _key: string, text: string) => text,
    fetchJson, MUSIC_TRENDS_ENABLED: enabled, musicFragment: fragment,
    laneReady: () => false, previewSeconds: 30, getStorage: () => memory,
    copyName: vi.fn(async () => undefined),
  })
  return { card, actions, fetchJson, fragment, memory, syncDownloadCta }
}

it('keeps stored music out of the burn payload when the catalog is disabled', async () => {
  const { card, actions, fetchJson, fragment } = setup(false)
  expect(actions.burnFlag()).toBeNull()
  musicPicks.set('clip-1', { id: 'track', artist: 'A', title: 'T', volume: 0.6, clipVolume: 1 })
  expect(await actions.musicForBurn(card)).toBeNull()
  expect(fetchJson).not.toHaveBeenCalled()
  expect(fragment).not.toHaveBeenCalled()
})

it('persists a selection before building the normalized burn payload', async () => {
  const { card, actions, fetchJson, fragment, memory, syncDownloadCta } = setup(true)
  const pick = { id: 'track', artist: 'A', title: 'T', volume: 0.7, clipVolume: 0.4,
    source: 'full', burn: true }
  actions.saveMusicPick(card, pick)
  expect(syncDownloadCta).toHaveBeenCalledWith(card)
  expect(memory.setItem).toHaveBeenCalledOnce()
  expect(await actions.musicForBurn(card)).toEqual({
    track_id: 'track', source: 'full', start: 4, length: 6, offset: 2,
    volume: 0.7, clip_volume: 0.4,
  })
  expect(fetchJson).toHaveBeenCalledOnce()
  expect(fragment).toHaveBeenCalledWith(card, pick)
  expect(actions.burnFlag()).toBe(true)
})
