import { describe, expect, it, vi } from 'vitest'
import { ColorGradeStore } from './colorGradeStore'

describe('ColorGradeStore', () => {
  it('stores stable snapshots and preserves zero and arbitrary fields', () => {
    const store = new ColorGradeStore()
    expect(store.has('clip')).toBe(false)
    expect(store.getSnapshot('clip')).toBeNull()

    const input = { exposure: 0, contrast: 1.25, custom: 'kept' }
    const snapshot = store.set('clip', input)
    expect(store.has('clip')).toBe(true)
    expect(store.get('clip')).toEqual(input)
    expect(store.getSnapshot('clip')).toBe(snapshot)
    expect(snapshot).not.toBe(input)
  })

  it('notifies only subscribers for the changed key and supports unsubscribe', () => {
    const store = new ColorGradeStore()
    const clipListener = vi.fn()
    const otherListener = vi.fn()
    const unsubscribe = store.subscribe('clip', clipListener)
    store.subscribe('other', otherListener)

    store.set('clip', { exposure: 0 })
    expect(clipListener).toHaveBeenCalledTimes(1)
    expect(otherListener).not.toHaveBeenCalled()
    unsubscribe()
    store.change('clip', 'exposure', 0.5)
    expect(clipListener).toHaveBeenCalledTimes(1)
  })

  it('clones and freezes nested input, and keeps separately assigned keys independent', () => {
    const store = new ColorGradeStore()
    const nested = { curve: [0, 0.5, 1] }
    const input = { exposure: 0, nested }
    const first = store.set('one', input)
    const second = store.set('two', input)
    const firstNested = first.nested as { curve: number[] }
    const secondNested = second.nested as { curve: number[] }

    expect(first).not.toBe(input)
    expect(firstNested).not.toBe(nested)
    expect(firstNested).not.toBe(secondNested)
    expect(Object.isFrozen(first)).toBe(true)
    expect(Object.isFrozen(firstNested)).toBe(true)
    expect(Object.isFrozen(firstNested.curve)).toBe(true)
    nested.curve[0] = 8
    expect(firstNested.curve[0]).toBe(0)
    expect(secondNested.curve[0]).toBe(0)
  })

  it('changes and resets immutably, then clear notifies all subscribed keys', () => {
    const store = new ColorGradeStore()
    const firstListener = vi.fn()
    const secondListener = vi.fn()
    store.set('one', { exposure: 0, tint: 0.2 })
    const before = store.getSnapshot('one')
    store.subscribe('one', firstListener)
    store.subscribe('two', secondListener)

    const changed = store.change('one', 'exposure', 0)
    expect(changed).not.toBe(before)
    expect(changed).toEqual({ exposure: 0, tint: 0.2 })
    const reset = store.reset('one', { exposure: 0, custom: 'default' })
    expect(reset).toEqual({ exposure: 0, custom: 'default' })
    expect(firstListener).toHaveBeenCalledTimes(2)

    store.set('two', { contrast: 0 })
    store.clear()
    expect(store.has('one')).toBe(false)
    expect(store.getSnapshot('one')).toBeNull()
    expect(store.has('two')).toBe(false)
    expect(firstListener).toHaveBeenCalledTimes(3)
    expect(secondListener).toHaveBeenCalledTimes(2)
  })

  it('retains live clips and notifies a removed clip once', () => {
    const store = new ColorGradeStore()
    const removed = vi.fn()
    store.set('live', { brightness: 0.2 })
    store.set('gone', { brightness: 0.3 })
    store.subscribe('gone', removed)
    store.retain(new Set(['live']))
    expect(store.get('live')).toEqual({ brightness: 0.2 })
    expect(store.has('gone')).toBe(false)
    expect(removed).toHaveBeenCalledTimes(1)
    store.retain(new Set(['live']))
    expect(removed).toHaveBeenCalledTimes(1)
  })
})
