import { describe, expect, it, vi } from 'vitest'
import type { FootagePick } from '../../shared/media/footage'
import { FootageSelectionStore } from './footageSelectionStore'

const pick: FootagePick = {
  id: 'clip-a', position: 'bottom', share: 0.45, focus: 0.5, start: 0, volume: 0,
}

describe('FootageSelectionStore', () => {
  it('isolates keys and returns a stable snapshot until that key changes', () => {
    const store = new FootageSelectionStore()
    const empty = store.getSnapshot('a')
    expect(store.getSnapshot('a')).toBe(empty)

    store.setPick('b', pick)
    expect(store.getSnapshot('a')).toBe(empty)
    expect(store.getSnapshot('b').pick?.id).toBe('clip-a')
  })

  it('notifies only for meaningful changes and supports per-key subscriptions', () => {
    const store = new FootageSelectionStore()
    const a = vi.fn()
    const b = vi.fn()
    store.subscribe('a', a)
    store.subscribe('b', b)

    store.setPick('a', pick)
    const selected = store.getSnapshot('a')
    store.setPick('a', { ...pick })
    expect(store.getSnapshot('a')).toBe(selected)
    expect(a).toHaveBeenCalledTimes(1)
    expect(b).not.toHaveBeenCalled()
  })

  it('keeps status transient and publishes state and status changes in one snapshot', () => {
    const store = new FootageSelectionStore()
    store.setState('a', { pick, burned: 'burn-key' })
    const withState = store.getSnapshot('a')
    const withStatus = store.setStatus('a', { text: 'Preparing', kind: 'busy' })

    expect(withStatus).not.toBe(withState)
    expect(withStatus).toMatchObject({ pick, burned: 'burn-key', status: { text: 'Preparing', kind: 'busy' } })
    store.setStatus('a', null)
    expect(store.getSnapshot('a').status).toBeNull()
    expect(store.getSnapshot('a').pick).toEqual(pick)
    expect(store.getSnapshot('a').burned).toBe('burn-key')
  })

  it('updates picks immutably and protects snapshots from caller mutation', () => {
    const store = new FootageSelectionStore()
    store.setPick('a', pick)
    const before = store.getSnapshot('a')
    const next = store.updatePick('a', { share: 0.6 })

    expect(next).not.toBe(before)
    expect(next.pick).not.toBe(before.pick)
    expect(next.pick?.share).toBe(0.6)
    expect(before.pick?.share).toBe(0.45)
    expect(Object.isFrozen(next)).toBe(true)
    expect(Object.isFrozen(next.pick)).toBe(true)
    expect(() => { (next.pick as FootagePick).share = 0.1 }).toThrow()
  })

  it('supports updater functions, burned updates, ensure, clear and clearAll', () => {
    const store = new FootageSelectionStore()
    const a = vi.fn()
    store.subscribe('a', a)
    store.ensure('a', { pick, burned: null })
    store.updatePick('a', current => ({ ...current, focus: 0.8 }))
    store.setBurned('a', 'burn-key')
    expect(store.get('a')).toMatchObject({ pick: { focus: 0.8 }, burned: 'burn-key' })

    store.clear('a')
    expect(store.getSnapshot('a').pick).toBeNull()
    expect(a).toHaveBeenCalledTimes(4)

    store.setPick('b', pick)
    store.clearAll()
    expect(store.getSnapshot('b').pick).toBeNull()
  })
})
