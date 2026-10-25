import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  center, clear, clearUi, ensure, get, getGeneration, getSnapshot, has, setCrop, setLocked, setMode,
  setUi, subscribe, update,
} from './framingStore'

afterEach(() => clear())

describe('framingStore', () => {
  it('initializes legacy defaults and preserves the first clip state', () => {
    const versions = [{ version_id: 'v1' }]
    const first = ensure('card-1', {
      vertical_used: 'smart', vertical_template: 'auto', versions,
    })

    expect(first).toMatchObject({
      mode: 'smart',
      manual_crop: { x: 0.3418, y: 0, width: 0.3164, height: 1 },
      aspect_locked: true,
      versions,
      active_version: 'v1',
      status: null,
      busy: false,
    })
    expect(Object.isFrozen(first)).toBe(true)
    expect(Object.isFrozen(first.manual_crop)).toBe(true)
    expect(Object.isFrozen(first.versions)).toBe(true)
    expect(ensure('card-1', { vertical_used: 'blur' })).toBe(first)
    expect(ensure('card-2')).toMatchObject({ mode: 'auto', versions: [] })
  })

  it('returns stable snapshots until an immutable update and notifies card subscribers', () => {
    const listener = vi.fn()
    const stop = subscribe('card-1', listener)
    const original = ensure('card-1')

    expect(getSnapshot('card-1')).toBe(original)
    expect(get('card-1')).toBe(original)
    expect(has('card-1')).toBe(true)
    expect(getSnapshot('missing')).toBeUndefined()

    expect(setMode('card-1', 'manual')).not.toBe(original)
    const changed = getSnapshot('card-1')!
    expect(changed.mode).toBe('manual')
    expect(original.mode).toBe('auto')
    expect(listener).toHaveBeenCalledOnce()
    expect(setMode('card-1', 'manual')).toBe(changed)
    expect(listener).toHaveBeenCalledOnce()

    stop()
    setLocked('card-1', false)
    expect(listener).toHaveBeenCalledOnce()
  })

  it('updates crop, lock, versions, active version, and optional badge without mutating old snapshots', () => {
    const original = ensure('card-1')
    const crop = { x: 0.2, y: 0.1, width: 0.4, height: 0.8 }
    setCrop('card-1', crop)
    setLocked('card-1', false)
    const updated = update('card-1', {
      versions: [{ version_id: 'v2' }], active_version: 'v2', badge: 'v2 (manual)',
    })

    expect(updated).toMatchObject({
      manual_crop: crop, aspect_locked: false, active_version: 'v2', badge: 'v2 (manual)',
    })
    expect(original).toMatchObject({
      manual_crop: { x: 0.3418, y: 0, width: 0.3164, height: 1 },
      aspect_locked: true, active_version: 'v1',
    })
    expect(Object.isFrozen(updated.manual_crop)).toBe(true)
  })

  it('centers the crop and manages request status and busy state', () => {
    setCrop('card-1', { x: 0.1, y: 0.1, width: 0.2, height: 0.2 })
    const centered = center('card-1')
    expect(centered.manual_crop).toEqual({ x: 0.3418, y: 0, width: 0.3164, height: 1 })

    const listener = vi.fn()
    subscribe('card-1', listener)
    setUi('card-1', { kind: 'busy', text: 'Rendering…' }, true)
    expect(getSnapshot('card-1')).toMatchObject({ status: { kind: 'busy', text: 'Rendering…' }, busy: true })
    clearUi('card-1')
    expect(getSnapshot('card-1')).toMatchObject({ status: null, busy: false })
    expect(listener).toHaveBeenCalledTimes(2)
  })

  it('clear removes all snapshots and notifies current subscribers', () => {
    const before = getGeneration()
    ensure('card-1')
    ensure('card-2')
    const listener = vi.fn()
    subscribe('card-1', listener)

    clear()

    expect(getGeneration()).toBe(before + 1)

    expect(has('card-1')).toBe(false)
    expect(has('card-2')).toBe(false)
    expect(listener).toHaveBeenCalledOnce()
  })
})
