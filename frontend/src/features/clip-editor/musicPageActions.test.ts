import { afterEach, expect, it, vi } from 'vitest'
import { createMusicPageActions } from './musicPageActions.js'
import { musicPicks } from './musicPickStore'
import { musicPanelStore } from './musicPanelStore'

afterEach(() => musicPicks.clear())

it('releases page audio and ignores late catalog flags after leaving', async () => {
  const { card, actions } = setup(true)
  const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue()
  let resolveTrends!: (value: { burn: boolean; full: boolean; tracks: never[] }) => void
  const oldFetch = vi.fn(() => new Promise(resolve => { resolveTrends = resolve }))
  const old = createMusicPageActions({
    stageCard: () => card, withCard: (_key: string, action: (node: HTMLElement) => void) => action(card),
    syncDownloadCta: vi.fn(), currentTr: () => ({}), t: (_tr: object, _key: string, text: string) => text,
    fetchJson: oldFetch, MUSIC_TRENDS_ENABLED: true, musicFragment: () => ({ start: 0, length: 5, offset: 0 }),
    laneReady: () => false, previewSeconds: 30, getStorage: () => localStorage, copyName: vi.fn(),
  })
  try {
    old.musicPlay.listen({ card, trackId: 'old', url: '/old.mp3' })
    const loading = old.musicPort.catalog.loadTrends()
    musicPanelStore.setPlaying('listen', 'clip-1', 'new')
    musicPanelStore.setBurn(true)
    old.dispose()
    expect(pause).toHaveBeenCalled()
    expect(musicPanelStore.getSnapshot().trackId).toBe('new')
    resolveTrends({ burn: false, full: false, tracks: [] })
    await loading
    expect(musicPanelStore.getSnapshot().burn).toBe(true)
  } finally {
    actions.musicPlay.stop()
    pause.mockRestore()
    play.mockRestore()
    musicPanelStore.setPlaying(null, null, null)
    musicPanelStore.setBurn(null)
  }
})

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
