import { describe, expect, it, vi } from 'vitest'
import { TitleOverlayViewStore } from './titleOverlayViewStore'

describe('TitleOverlayViewStore', () => {
  it('isolates video state by card and resets a reused key', () => {
    const store = new TitleOverlayViewStore()
    const onChat = vi.fn()
    const onMl = vi.fn()
    const stopChat = store.subscribe('chat-c1', onChat)
    store.subscribe('ml-c1', onMl)
    const empty = store.getSnapshot('chat-c1')

    store.setFrameWidth('chat-c1', 320)
    store.setHidden('chat-c1', true)
    expect(store.getSnapshot('chat-c1')).toEqual({ frameWidth: 320, hidden: true })
    expect(store.getSnapshot('ml-c1')).toBe(empty)
    expect(onChat).toHaveBeenCalledTimes(2)
    expect(onMl).not.toHaveBeenCalled()

    store.setHidden('chat-c1', true)
    expect(onChat).toHaveBeenCalledTimes(2)
    store.reset('chat-c1')
    expect(store.getSnapshot('chat-c1')).toBe(empty)
    expect(onChat).toHaveBeenCalledTimes(3)
    stopChat()
    store.setHidden('chat-c1', true)
    expect(onChat).toHaveBeenCalledTimes(3)
    store.retain(new Set(['ml-c1']))
    expect(store.getSnapshot('chat-c1')).toBe(empty)
  })
})
