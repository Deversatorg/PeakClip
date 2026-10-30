import { describe, expect, it, vi } from 'vitest'
import { ClipTitleProfileStore } from './clipTitleProfileStore'

describe('ClipTitleProfileStore', () => {
  it('keeps a retained card profile and takes a new server profile for a fresh card', () => {
    const store = new ClipTitleProfileStore()
    store.ensure('clip-a', 'tiktok_classic')
    store.ensure('clip-a', 'editorial_serif')
    expect(store.getSnapshot('clip-a')).toBe('tiktok_classic')
    store.set('clip-a', 'editorial_serif')
    expect(store.getSnapshot('clip-a')).toBe('editorial_serif')
  })

  it('notifies only the subscribed card and clears disappeared cards', () => {
    const store = new ClipTitleProfileStore()
    const onA = vi.fn()
    const onB = vi.fn()
    const stopA = store.subscribe('clip-a', onA)
    store.subscribe('clip-b', onB)
    store.ensure('clip-a', 'classic')
    store.set('clip-a', 'classic')
    expect(onA).toHaveBeenCalledTimes(1)
    expect(onB).not.toHaveBeenCalled()
    store.retain(new Set(['clip-b']))
    expect(store.getSnapshot('clip-a')).toBe('')
    expect(onA).toHaveBeenCalledTimes(2)
    stopA()
    store.ensure('clip-a', 'new-run')
    expect(onA).toHaveBeenCalledTimes(2)
    store.clearAll()
    expect(store.getSnapshot('clip-a')).toBe('')
  })
})
