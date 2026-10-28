import { afterEach, describe, expect, it, vi } from 'vitest'
import { clearAll, ensure, freshVersionSeed, generation, getSnapshot, keyGeneration, reset, retain, setUi, setVersions, subscribe } from './versionStore'
import type { ClipVersion } from './VersionStrip'

afterEach(() => clearAll())

describe('versionStore', () => {
  it('seeds once and derives the active version from active version metadata', () => {
    const versions: ClipVersion[] = [
      { version_id: 'v1' },
      { version_id: 'v2', active: true },
    ]
    const first = ensure('clip-a', versions)

    expect(first).toMatchObject({ versions, activeVersion: 'v2', busy: false, status: null, error: null })
    expect(Object.isFrozen(first)).toBe(true)
    expect(Object.isFrozen(first.versions)).toBe(true)
    expect(ensure('clip-a', [{ version_id: 'v3', active: true }])).toBe(first)
    expect(getSnapshot('clip-a')).toBe(first)
    expect(getSnapshot('missing')).toBeUndefined()
  })

  it('uses explicit active selection and falls back from version_id to id', () => {
    expect(ensure('clip-a', [{ id: 7, active: true }], 'chosen').activeVersion).toBe('chosen')
    expect(ensure('clip-b', [{ id: 7, active: true }]).activeVersion).toBe(7)
    expect(setVersions('clip-a', [{ id: 8, active: true }]).activeVersion).toBe(8)
    expect(ensure('clip-c', [{ id: 9, active: true }], null).activeVersion).toBeNull()
  })

  it('updates immutably, preserves UI state across version updates, and suppresses unchanged writes', () => {
    const versions: ClipVersion[] = [{ version_id: 'v1' }]
    const initial = ensure('clip-a', versions)
    setUi('clip-a', { busy: true, status: 'Switching', error: null })
    const busy = getSnapshot('clip-a')!
    const updated = setVersions('clip-a', [{ version_id: 'v2', active: true }])

    expect(updated).toMatchObject({ activeVersion: 'v2', busy: true, status: 'Switching' })
    expect(initial.versions).toEqual(versions)
    expect(initial.activeVersion).toBeNull()
    expect(setVersions('clip-a', [{ version_id: 'v2', active: true }])).not.toBe(updated)
    // Same item identities produce a stable snapshot.
    const stable = setVersions('clip-b', versions)
    expect(setVersions('clip-b', versions)).toBe(stable)
    expect(busy).not.toBe(updated)
  })

  it('isolates subscriptions by key and supports unsubscribe', () => {
    const first = vi.fn()
    const second = vi.fn()
    const stop = subscribe('clip-a', first)
    subscribe('clip-b', second)

    setUi('clip-a', { busy: true })
    expect(first).toHaveBeenCalledOnce()
    expect(second).not.toHaveBeenCalled()
    stop()
    setUi('clip-a', { busy: false })
    expect(first).toHaveBeenCalledOnce()
  })

  it('clears snapshots and notifies subscribers while keeping them subscribed', () => {
    ensure('clip-a', [{ version_id: 'v1' }])
    const listener = vi.fn()
    subscribe('clip-a', listener)

    const before = generation()
    clearAll()
    expect(generation()).toBe(before + 1)
    expect(getSnapshot('clip-a')).toBeUndefined()
    expect(listener).toHaveBeenCalledOnce()

    setUi('clip-a', { status: 'Ready' })
    expect(listener).toHaveBeenCalledTimes(2)
    expect(getSnapshot('clip-a')).toMatchObject({ status: 'Ready' })
  })

  it('forgets disappeared cards and seeds a fresh card from the server', () => {
    ensure('removed', [{ version_id: 'v1', active: true }])
    setVersions('removed', [{ version_id: 'v2', active: true }], 'v2')
    setUi('removed', { busy: true, status: 'Switching' })
    const kept = ensure('kept', [{ version_id: 'v4', active: true }])
    const listener = vi.fn()
    subscribe('removed', listener)
    const oldEpoch = keyGeneration('removed')

    retain(new Set(['kept']))
    expect(getSnapshot('removed')).toBeUndefined()
    expect(getSnapshot('kept')).toBe(kept)
    expect(keyGeneration('removed')).toBe(oldEpoch + 1)
    expect(listener).toHaveBeenCalledOnce()
    retain(new Set(['kept']))
    expect(keyGeneration('removed')).toBe(oldEpoch + 1)

    expect(reset('removed', [{ version_id: 'v1', active: true }], 'v1')).toMatchObject({
      activeVersion: 'v1', busy: false, status: null, error: null,
    })
    expect(listener).toHaveBeenCalledTimes(2)
  })

  it('refreshes a fresh replacement without overwriting a retained local choice', () => {
    const old = ensure('clip-a', [{ version_id: 'v1', active: true }])
    setVersions('clip-a', [{ version_id: 'v2', active: true }], 'v2')
    expect(ensure('clip-a', [{ version_id: 'v3', active: true }]).activeVersion).toBe('v2')
    const oldEpoch = keyGeneration('clip-a')
    expect(reset('clip-a', [{ version_id: 'v3', active: true }], 'v3').activeVersion).toBe('v3')
    expect(keyGeneration('clip-a')).toBe(oldEpoch + 1)
    expect(getSnapshot('clip-a')).not.toBe(old)
  })

  it('uses the server version for a fresh twin when its file differs from the chat selection', () => {
    const chat = setVersions('chat-clip', [{ version_id: 'v2', active: true }], 'v2')
    const serverVersions: ClipVersion[] = [
      { version_id: 'v1', active: true }, { version_id: 'v2', active: false },
    ]
    expect(freshVersionSeed(serverVersions, 'v1', chat)).toEqual({
      versions: serverVersions, activeVersion: 'v1',
    })
    expect(freshVersionSeed(serverVersions, 'v2', chat)).toEqual({
      versions: chat.versions, activeVersion: 'v2',
    })
  })
})
