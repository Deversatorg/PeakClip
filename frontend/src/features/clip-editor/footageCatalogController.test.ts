import { describe, expect, it, vi } from 'vitest'
import { FootageCatalogController, type FootageCatalogData } from './footageCatalogController'

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

const catalog = (id: string): FootageCatalogData => ({ items: [{ id, title: id, category: 'games' }] })

describe('FootageCatalogController', () => {
  it('deduplicates loads across keys, caches the result, and emits stable immutable snapshots', async () => {
    const pending = deferred<FootageCatalogData>()
    const fetchCatalog = vi.fn(() => pending.promise)
    const onLoaded = vi.fn()
    const controller = new FootageCatalogController({ fetchCatalog, onLoaded })
    const first = controller.ensure('a')
    controller.ensure('b')
    const notifications = vi.fn()
    controller.subscribe('a', notifications)

    const a = controller.load('a')
    const b = controller.load('b')
    expect(fetchCatalog).toHaveBeenCalledTimes(1)
    expect(first.items).toEqual([])
    pending.resolve(catalog('clip'))
    await Promise.all([a, b])
    expect(controller.getSnapshot('a')?.items).toEqual([{ id: 'clip', title: 'clip', category: 'games' }])
    expect(onLoaded).toHaveBeenCalledTimes(2)
    expect(notifications).toHaveBeenCalledTimes(2)
    await controller.loadCatalog()
    expect(fetchCatalog).toHaveBeenCalledTimes(1)
  })

  it('forgets a rejected shared request and retries on the next load', async () => {
    const fetchCatalog = vi.fn()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(catalog('retry'))
    const controller = new FootageCatalogController({ fetchCatalog })
    await controller.load('a')
    expect(controller.getSnapshot('a')).toMatchObject({ loading: false, error: true })
    await controller.load('b')
    expect(controller.getSnapshot('b')).toMatchObject({ loading: false, error: false, items: [{ id: 'retry' }] })
    expect(fetchCatalog).toHaveBeenCalledTimes(2)
  })

  it('ignores a response after its key is disposed and recreated', async () => {
    const old = deferred<FootageCatalogData>()
    const next = deferred<FootageCatalogData>()
    const fetchCatalog = vi.fn().mockReturnValueOnce(old.promise).mockReturnValueOnce(next.promise)
    const controller = new FootageCatalogController({ fetchCatalog })
    controller.ensure('card')
    const stale = controller.load('card')
    controller.dispose('card')
    controller.ensure('card')
    // Force a distinct request so the recreated card has its own result.
    const currentRequest = controller.loadCatalog(true)
    const currentLoad = controller.load('card')
    next.resolve(catalog('current'))
    await Promise.all([currentRequest, currentLoad])
    old.resolve(catalog('stale'))
    await stale
    expect(controller.getSnapshot('card')?.items.map(item => item.id)).toEqual(['current'])
  })

  it('ignores an older refresh response on the same card', async () => {
    const old = deferred<FootageCatalogData>()
    const fresh = deferred<FootageCatalogData>()
    const fetchCatalog = vi.fn().mockReturnValueOnce(old.promise).mockReturnValueOnce(fresh.promise)
    const controller = new FootageCatalogController({ fetchCatalog })
    const first = controller.load('card')
    controller.loadCatalog(true)
    const second = controller.load('card')
    fresh.resolve(catalog('fresh'))
    await second
    old.resolve(catalog('old'))
    await first
    expect(controller.getSnapshot('card')?.items.map(item => item.id)).toEqual(['fresh'])
  })

  it('handles category and upload state, including opening an empty own category', async () => {
    const controller = new FootageCatalogController({ fetchCatalog: vi.fn().mockResolvedValue(catalog('preset')) })
    const original = controller.ensure('card')
    controller.setCategory('card', 'own')
    expect(controller.getSnapshot('card')).toMatchObject({ category: 'own', uploadOpen: false })
    await controller.load('card')
    expect(controller.getSnapshot('card')).toMatchObject({ category: 'own', uploadOpen: true })
    controller.setUploadOpen('card', false)
    controller.setUploadStatus('card', { text: 'Uploading', kind: 'busy' })
    expect(controller.getSnapshot('card')).toMatchObject({ uploadOpen: false, uploadStatus: { text: 'Uploading', kind: 'busy' } })
    expect(original.category).toBe('all')
    controller.showOwn('other')
    expect(controller.getSnapshot('other')).toMatchObject({ category: 'own', uploadOpen: true })
  })
})
