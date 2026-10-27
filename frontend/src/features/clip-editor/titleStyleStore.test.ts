// @vitest-environment node
import { describe, expect, it, vi } from 'vitest'
import { TitleStyleStore } from './titleStyleStore'

const base = { colour: '#ffffff', size: 1, mode: 'intro', position: 'center' }

describe('TitleStyleStore', () => {
  it('initializes from defaults, remembered choices, and the active clip in order', () => {
    const store = new TitleStyleStore()
    expect(store.ensure('a', base, { colour: '#ff0000', size: 1.2 },
      '{"colour":"#00ff00","mode":"off"}')).toEqual({
      colour: '#00ff00', size: 1.2, mode: 'intro', position: 'center',
    })
    expect(store.isOff('a')).toBe(true)
    expect(store.ensure('a', base, null, null)).toBe(store.get('a'))
    expect(store.ensure('missing', null, null)).toBeNull()
    expect(store.has('missing')).toBe(false)
  })

  it('keeps clip snapshots separate and notifies only the edited clip', () => {
    const store = new TitleStyleStore()
    store.ensure('chat', base, null)
    store.ensure('ml', base, null)
    const chat = vi.fn()
    const ml = vi.fn()
    const unsubscribe = store.subscribe('chat', chat)
    store.subscribe('ml', ml)
    const before = store.getSnapshot('chat')
    store.change('chat', { kind: 'knob', name: 'size', value: 1.4 })
    expect(store.get('chat')?.size).toBe(1.4)
    expect(store.get('ml')?.size).toBe(1)
    expect(store.getSnapshot('chat')).not.toBe(before)
    expect(chat).toHaveBeenCalledOnce()
    expect(ml).not.toHaveBeenCalled()
    store.merge('chat', { size: 1.4 })
    expect(chat).toHaveBeenCalledOnce()
    unsubscribe()
    store.change('chat', { kind: 'position', value: 'top' })
    expect(chat).toHaveBeenCalledOnce()
  })

  it('tracks the per-clip off flag without spreading it into shared styling', () => {
    const store = new TitleStyleStore()
    store.ensure('a', base, null)
    store.ensure('b', base, null)
    const changed = vi.fn()
    store.subscribe('a', changed)
    store.setOff('a', true)
    expect(store.isOff('a')).toBe(true)
    expect(store.isOff('b')).toBe(false)
    expect(store.get('a')?.mode).toBe('intro')
    store.setOff('a', true)
    expect(changed).toHaveBeenCalledOnce()
    store.setOff('a', false)
    expect(changed).toHaveBeenCalledTimes(2)
  })

  it('copies both styling and the off flag to a paired card without sharing a mutable object', () => {
    const store = new TitleStyleStore()
    store.ensure('chat', base, null, { mode: 'off', colour: '#ff0000' })
    store.copy('ml', 'chat')
    expect(store.get('ml')).toEqual(store.get('chat'))
    expect(store.isOff('ml')).toBe(true)
    store.merge('chat', { colour: '#00ff00' })
    expect(store.get('ml')?.colour).toBe('#ff0000')
  })

  it('keeps styles immutable and clears all card state between runs', () => {
    const store = new TitleStyleStore()
    const initial = store.ensure('a', base, null)!
    const saved = store.set('b', initial)
    store.merge('a', { colour: '#00ff00' })
    expect(initial.colour).toBe('#ffffff')
    expect(saved.colour).toBe('#ffffff')
    expect(Object.isFrozen(initial)).toBe(true)
    store.clear()
    expect(store.getSnapshot('a')).toEqual({ values: null, off: false })
    expect(store.has('b')).toBe(false)
  })
})
