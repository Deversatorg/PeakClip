import { describe, expect, it, vi } from 'vitest'
import { ClipFileLinksStore } from './clipFileLinksStore'

const first = { wideUrl: '/files/one.mp4', originalUrl: '/files/one.mp4',
  verticalUrl: '/files/one-v.mp4', subtitleUrl: '/files/one.ass' }

describe('ClipFileLinksStore', () => {
  it('keeps the active version when a delayed server list seeds the same clip', () => {
    const store = new ClipFileLinksStore()
    store.ensure('chat-a', first)
    store.patch('chat-a', { wideUrl: '/files/version-2.mp4', subtitleUrl: '/files/version-2.ass' })
    store.ensure('chat-a', { ...first, wideUrl: '/files/old-server-reply.mp4' })
    expect(store.get('chat-a')).toEqual({ ...first, wideUrl: '/files/version-2.mp4',
      subtitleUrl: '/files/version-2.ass' })
    expect(store.get('chat-a')?.originalUrl).toBe(first.originalUrl)
  })

  it('separates paired cards and clears links before another run or account', () => {
    const store = new ClipFileLinksStore()
    store.ensure('chat-a', first)
    store.ensure('ml-a', { ...first, wideUrl: '/files/ml.mp4' })
    store.patch('chat-a', { wideUrl: '/files/chat-v2.mp4' })
    expect(store.get('ml-a')?.wideUrl).toBe('/files/ml.mp4')
    store.retain(new Set(['ml-a']))
    expect(store.get('chat-a')).toBeUndefined()
    expect(store.get('ml-a')?.wideUrl).toBe('/files/ml.mp4')
    store.clearAll()
    expect(store.get('chat-a')).toBeUndefined()
    expect(store.ensure('chat-a', { ...first, wideUrl: '/files/new-account.mp4' }).wideUrl)
      .toBe('/files/new-account.mp4')
  })

  it('notifies only the subscribed clip and keeps unchanged snapshots stable', () => {
    const store = new ClipFileLinksStore()
    const onA = vi.fn()
    const onB = vi.fn()
    const stopA = store.subscribe('chat-a', onA)
    store.subscribe('chat-b', onB)
    const empty = store.getSnapshot('chat-a')
    expect(empty).toBe(store.getSnapshot('chat-a'))
    const firstSnapshot = store.ensure('chat-a', first)
    expect(onA).toHaveBeenCalledTimes(1)
    expect(onB).not.toHaveBeenCalled()
    expect(store.patch('chat-a', { wideUrl: first.wideUrl })).toBe(firstSnapshot)
    expect(onA).toHaveBeenCalledTimes(1)
    store.patch('chat-a', { wideUrl: '/files/version-2.mp4' })
    expect(onA).toHaveBeenCalledTimes(2)
    store.retain(new Set(['chat-b']))
    expect(store.getSnapshot('chat-a')).toBe(empty)
    expect(onA).toHaveBeenCalledTimes(3)
    stopA()
    store.ensure('chat-a', first)
    expect(onA).toHaveBeenCalledTimes(3)
    expect(onB).not.toHaveBeenCalled()
  })
})
