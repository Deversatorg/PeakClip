import { describe, expect, it, vi } from 'vitest'
import { MusicCatalogController, type MusicCatalogData } from './musicCatalogController'

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

const results = (id: string): MusicCatalogData => ({ tracks: [{ id }] })

describe('MusicCatalogController', () => {
  it('deduplicates chart loads, caches results, and publishes chart flags and accepted tracks', async () => {
    const request = deferred<MusicCatalogData>()
    const fetchTrends = vi.fn(() => request.promise)
    const onTracks = vi.fn()
    const onFlags = vi.fn()
    const onSyncSelection = vi.fn()
    const controller = new MusicCatalogController({ fetchTrends, search: vi.fn(), onTracks, onFlags, onSyncSelection })
    controller.ensure('a')
    controller.ensure('b')

    const a = controller.fill('a')
    const b = controller.fill('b')
    expect(fetchTrends).toHaveBeenCalledTimes(1)
    request.resolve({ tracks: [{ id: 'chart' }], burn: true, full: false })
    await Promise.all([a, b])
    expect(controller.getState('a')?.tracks).toEqual([{ id: 'chart' }])
    expect(onTracks).toHaveBeenCalledTimes(2)
    expect(onFlags).toHaveBeenCalledWith({ burn: true, full: false })
    expect(onSyncSelection).toHaveBeenCalledTimes(2)

    await controller.fill('a', true)
    expect(fetchTrends).toHaveBeenCalledTimes(1)
    expect(controller.getState('a')?.showAll).toBe(true)
  })

  it('deduplicates searches case-insensitively but sends the first original query', async () => {
    const request = deferred<MusicCatalogData>()
    const search = vi.fn(() => request.promise)
    const controller = new MusicCatalogController({ fetchTrends: vi.fn(), search })
    controller.ensure('a')
    controller.ensure('b')
    controller.setQuery('a', 'Night Drive')
    controller.setQuery('b', 'night drive')
    const a = controller.fill('a')
    const b = controller.fill('b')
    expect(search).toHaveBeenCalledTimes(1)
    expect(search).toHaveBeenCalledWith('Night Drive')
    request.resolve(results('found'))
    await Promise.all([a, b])
    expect(controller.getState('b')?.tracks).toEqual([{ id: 'found' }])
  })

  it('ignores stale query and disposed-card responses', async () => {
    const old = deferred<MusicCatalogData>()
    const fresh = deferred<MusicCatalogData>()
    const search = vi.fn((query: string) => query === 'old' ? old.promise : fresh.promise)
    const controller = new MusicCatalogController({ fetchTrends: vi.fn(), search })
    controller.ensure('card')
    controller.setQuery('card', 'old')
    const stale = controller.fill('card')
    controller.setQuery('card', 'new')
    const current = controller.fill('card')
    old.resolve(results('old-result'))
    await stale
    expect(controller.getState('card')?.tracks).toEqual([])
    fresh.resolve(results('new-result'))
    await current
    expect(controller.getState('card')?.tracks).toEqual([{ id: 'new-result' }])

    controller.setQuery('card', 'gone')
    const removed = deferred<MusicCatalogData>()
    search.mockImplementationOnce(() => removed.promise)
    const pending = controller.fill('card')
    controller.dispose('card')
    removed.resolve(results('orphan'))
    await pending
    expect(controller.getState('card')).toBeUndefined()
  })

  it('clears failed chart and search requests so the next fill retries', async () => {
    const fetchTrends = vi.fn()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(results('chart'))
    const search = vi.fn()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(results('search'))
    const controller = new MusicCatalogController({ fetchTrends, search })
    controller.ensure('chart')
    await controller.fill('chart')
    expect(controller.getState('chart')?.error).toBe('chart')
    await controller.fill('chart')
    expect(controller.getState('chart')?.tracks).toEqual([{ id: 'chart' }])
    expect(fetchTrends).toHaveBeenCalledTimes(2)

    controller.setQuery('search', 'query')
    await controller.fill('search')
    expect(controller.getState('search')?.error).toBe('search')
    await controller.fill('search')
    expect(controller.getState('search')?.tracks).toEqual([{ id: 'search' }])
    expect(search).toHaveBeenCalledTimes(2)
  })

  it('keeps an empty search on the chart path and resets show-all when the query changes', async () => {
    const fetchTrends = vi.fn().mockResolvedValue(results('chart'))
    const search = vi.fn()
    const controller = new MusicCatalogController({ fetchTrends, search })
    controller.ensure('card')
    await controller.fill('card', true)
    controller.setQuery('card', 'a')
    expect(controller.getState('card')?.showAll).toBe(false)
    await controller.fill('card')
    expect(fetchTrends).toHaveBeenCalledTimes(1)
    expect(search).not.toHaveBeenCalled()
  })

  it('publishes stable snapshots to React subscribers when query and results change', async () => {
    const controller = new MusicCatalogController({
      fetchTrends: vi.fn().mockResolvedValue(results('chart')),
      search: vi.fn().mockResolvedValue(results('night')),
    })
    controller.ensure('card')
    const first = controller.getSnapshot('card')
    const listener = vi.fn()
    const unsubscribe = controller.subscribe('card', listener)
    expect(controller.getSnapshot('card')).toBe(first)
    controller.setQuery('card', 'night')
    expect(controller.getSnapshot('card')).not.toBe(first)
    expect(first?.query).toBe('')
    await controller.fill('card')
    expect(controller.getSnapshot('card')?.tracks).toEqual([{ id: 'night' }])
    expect(listener).toHaveBeenCalledTimes(3)
    unsubscribe()
    controller.dispose('card')
    expect(listener).toHaveBeenCalledTimes(3)
  })
})
