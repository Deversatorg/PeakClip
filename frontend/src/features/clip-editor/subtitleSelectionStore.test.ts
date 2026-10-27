// @vitest-environment node
import { describe, expect, it, vi } from 'vitest'
import { SUB_LAST_KEY } from './subtitleModel'
import { SubtitleSelectionStore, type SubtitleStorage } from './subtitleSelectionStore'

function memoryStorage(seed: Record<string, string> = {}) {
  const data = new Map(Object.entries(seed))
  const storage: SubtitleStorage = {
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => { data.set(key, value) },
  }
  return { storage, data }
}

describe('SubtitleSelectionStore', () => {
  it('loads saved choices before version data, then falls back to active baked state and last style', () => {
    const { storage } = memoryStorage({
      'peakclip:subs:run-a:candidate-a': '{"enabled":false,"style":"neon_drop","position":"top"}',
      [SUB_LAST_KEY]: 'marker_box',
    })
    const store = new SubtitleSelectionStore(storage)

    expect(store.initialize('a', {
      runId: 'run-a', candidateId: 'candidate-a', versions: [{ active: true, subtitles: { style: 'minimal_pop' } }],
    })).toEqual({ enabled: false, style: 'neon_drop', position: 'top' })
    expect(store.initialize('b', {
      runId: 'run-b', candidateId: 'candidate-b', versions: [
        { active: false, subtitles: { style: 'neon_drop' } },
        { active: true, subtitles: { style: 'minimal_pop', position: 'middle' } },
      ],
    })).toEqual({ enabled: true, style: 'minimal_pop', position: 'middle' })
    expect(store.initialize('c', { runId: 'run-c', candidateId: 'candidate-c' }))
      .toEqual({ enabled: true, style: 'marker_box', position: 'auto' })
  })

  it('isolates keyed snapshots and exposes stable subscribe/getSnapshot methods', () => {
    const store = new SubtitleSelectionStore(null)
    store.initialize('a')
    store.initialize('b')
    const listener = vi.fn()
    const unsubscribe = store.subscribe('a', listener)
    const before = store.getSnapshot('a')

    store.change('a', { kind: 'position', value: 'top' })
    expect(listener).toHaveBeenCalledTimes(1)
    expect(store.getSnapshot('a')).toEqual({ ...before, position: 'top' })
    expect(store.getSnapshot('b')).toEqual(before)
    store.set('a', { ...store.getSnapshot('a') })
    expect(listener).toHaveBeenCalledTimes(1)
    unsubscribe()
    store.change('a', { kind: 'toggle' })
    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('supports legacy reads and initialization without persisting initial state', () => {
    const { storage, data } = memoryStorage({ [SUB_LAST_KEY]: 'marker_box' })
    const store = new SubtitleSelectionStore(storage)
    const state = store.ensure('clip-key', {
      candidate_id: 'candidate-7',
      versions: [{ active: true, subtitles: 'off' }],
    }, 'run-7')
    expect(store.has('clip-key')).toBe(true)
    expect(store.get('clip-key')).toEqual(state)
    expect(state).toEqual({ enabled: false, style: 'marker_box', position: 'auto' })
    expect(data.has('peakclip:subs:run-7:candidate-7')).toBe(false)
    store.set('clip-key', { ...state, enabled: true })
    expect(data.has('peakclip:subs:run-7:candidate-7')).toBe(false)
  })

  it('persists updates to the run/candidate key and remembers the last style', () => {
    const { storage, data } = memoryStorage()
    const store = new SubtitleSelectionStore(storage)
    store.initialize('clip', { runId: 'run-1', candidateId: 'clip-1' })
    store.change('clip', { kind: 'style', value: 'podcast_clean' })

    expect(data.get('peakclip:subs:run-1:clip-1')).toBe(JSON.stringify({
      enabled: true, style: 'podcast_clean', position: 'auto',
    }))
    expect(data.get(SUB_LAST_KEY)).toBe('podcast_clean')
    expect(data.has('peakclip:subs:run-1:clip-2')).toBe(false)
  })

  it('keeps a selection in memory if storage reads or writes throw', () => {
    const storage: SubtitleStorage = {
      getItem: () => { throw new Error('storage disabled') },
      setItem: () => { throw new Error('storage disabled') },
    }
    const store = new SubtitleSelectionStore(storage)
    expect(store.initialize('clip', { runId: 'run', candidateId: 'candidate' }))
      .toEqual({ enabled: true, style: 'tiktok_classic', position: 'auto' })
    expect(store.change('clip', { kind: 'style', value: 'impact_caps' }).style).toBe('impact_caps')
  })

  it('re-enables on style/position changes, updates version results, and clears memory without deleting preferences', () => {
    const { storage, data } = memoryStorage()
    const store = new SubtitleSelectionStore(storage)
    store.initialize('clip', { runId: 'run', candidateId: 'candidate' })
    store.change('clip', { kind: 'toggle' })
    expect(store.getSnapshot('clip').enabled).toBe(false)
    expect(store.change('clip', { kind: 'position', value: 'bottom' }))
      .toEqual({ enabled: true, style: 'tiktok_classic', position: 'bottom' })

    store.applyVersion('clip', 'off')
    expect(store.getSnapshot('clip')).toEqual({ enabled: false, style: 'tiktok_classic', position: 'bottom' })
    store.applyVersion('clip', { style: 'neon_drop', position: 'middle' })
    expect(store.getSnapshot('clip')).toEqual({ enabled: true, style: 'neon_drop', position: 'middle' })
    expect(data.get('peakclip:subs:run:candidate')).toBe(JSON.stringify(store.getSnapshot('clip')))
    // Switching versions does not change the last style chosen by hand.
    expect(data.get(SUB_LAST_KEY)).toBe('tiktok_classic')

    const stored = data.get('peakclip:subs:run:candidate')
    store.clear('clip')
    expect(store.getSnapshot('clip')).toEqual({ enabled: true, style: 'tiktok_classic', position: 'auto' })
    expect(data.get('peakclip:subs:run:candidate')).toBe(stored)
  })

  it('drops every initialized key on a full clear and notifies subscribers', () => {
    const store = new SubtitleSelectionStore(null)
    store.initialize('one')
    store.initialize('two')
    const one = vi.fn()
    const two = vi.fn()
    store.subscribe('one', one)
    store.subscribe('two', two)
    store.clear()
    expect(store.getSnapshot('one')).toEqual({ enabled: true, style: 'tiktok_classic', position: 'auto' })
    expect(store.getSnapshot('two')).toEqual({ enabled: true, style: 'tiktok_classic', position: 'auto' })
    expect(one).toHaveBeenCalledOnce()
    expect(two).toHaveBeenCalledOnce()
  })
})
