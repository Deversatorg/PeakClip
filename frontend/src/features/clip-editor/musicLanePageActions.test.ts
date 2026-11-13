import { afterEach, expect, it, vi } from 'vitest'
import { musicPicks } from './musicPickStore'
import { musicLaneStore } from './musicLaneStore'
import { createMusicLanePageActions } from './musicLanePageActions.js'

afterEach(() => {
  musicPicks.clear()
  musicLaneStore.clear()
  document.body.innerHTML = ''
})

function card() {
  const node = document.createElement('article')
  node.dataset.clipKey = 'clip-1'
  node.innerHTML = '<div class="clip__music" data-duration="9" data-peak="3"></div><div class="clip__music-lane"></div>'
  document.body.append(node)
  return node
}

it('discards a late shape for a track that is no longer picked', async () => {
  const node = card()
  const first = { id: 'old', artist: 'A', title: 'Old', volume: 0.6, clipVolume: 1 }
  const next = { ...first, id: 'new', title: 'New' }
  musicPicks.set('clip-1', first)
  let answer!: (value: object) => void
  const request = new Promise<object>(resolve => { answer = resolve })
  const saveMusicPick = vi.fn()
  const actions = createMusicLanePageActions({
    previewSeconds: 30, musicPlay: {}, musicFullAllowed: async () => false,
    fetchJson: () => request, currentTr: () => ({}), t: (_tr: object, _key: string, fallback: string) => fallback,
    saveMusicPick, stopMusic: vi.fn(), tryOnClip: vi.fn(), soloFragment: vi.fn(),
  })
  const loading = actions.loadLaneAudio(node, first)
  await Promise.resolve()
  musicPicks.set('clip-1', next)
  answer({ duration: 30, peaks: [0.2, 0.7] })
  await loading
  expect(musicLaneStore.getSnapshot('clip-1').shape).toBeNull()
  expect(saveMusicPick).not.toHaveBeenCalled()
})

it('a released editor page cannot publish a late shape for a still connected card', async () => {
  const node = card()
  const pick = { id: 'track', artist: 'A', title: 'Track', volume: 0.6, clipVolume: 1 }
  musicPicks.set('clip-1', pick)
  let answer!: (value: object) => void
  let alive = true
  const saveMusicPick = vi.fn()
  const actions = createMusicLanePageActions({
    previewSeconds: 30, musicPlay: {}, musicFullAllowed: async () => false,
    fetchJson: () => new Promise(resolve => { answer = resolve }),
    alive: () => alive, currentTr: () => ({}), t: (_tr: object, _key: string, fallback: string) => fallback,
    saveMusicPick, stopMusic: vi.fn(), tryOnClip: vi.fn(), soloFragment: vi.fn(),
  })
  const loading = actions.loadLaneAudio(node, pick)
  await Promise.resolve()
  alive = false
  answer({ duration: 30, peaks: [0.2] })
  await loading
  expect(musicLaneStore.getSnapshot('clip-1').shape).toBeNull()
  expect(saveMusicPick).not.toHaveBeenCalled()
})

it('normalizes a committed fragment before saving and restarts a playing try-on', () => {
  const node = card()
  const pick = { id: 'track', artist: 'A', title: 'Track', volume: 0.6, clipVolume: 1,
    source: 'preview', duration: 30, start: 28, length: 20, offset: 8 }
  musicPicks.set('clip-1', pick)
  const order: string[] = []
  const actions = createMusicLanePageActions({
    previewSeconds: 30, musicPlay: { card: node, mode: 'try' }, musicFullAllowed: async () => false,
    fetchJson: async () => ({}), currentTr: () => ({}), t: (_tr: object, _key: string, fallback: string) => fallback,
    saveMusicPick: (_card: HTMLElement, saved: typeof pick) => { order.push(`save:${saved.start}:${saved.length}:${saved.offset}`) },
    stopMusic: () => { order.push('stop') }, tryOnClip: () => { order.push('try') }, soloFragment: vi.fn(),
  })
  actions.applyFragment(node, pick, true)
  expect(pick.start + pick.length).toBeLessThanOrEqual(30)
  expect(order).toEqual([`save:${pick.start}:${pick.length}:${pick.offset}`, 'stop', 'try'])
})
