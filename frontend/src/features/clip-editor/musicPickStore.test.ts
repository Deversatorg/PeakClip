import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  MusicPickStore, musicPicks, musicStoreKey, persistMusicPick, restoreMusicPick, setMusicPick,
  type MusicPick,
} from './musicPickStore'

const savedPick = {
  id: 'track-1', artist: 'Artist', title: 'Song', preview: 'https://music.test/preview',
  volume: 0.45, clipVolume: 0.8, start: 6, length: 12, offset: 2,
} satisfies MusicPick

function memory() {
  const items = new Map<string, string>()
  return {
    items,
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => { items.set(key, value) },
    removeItem: (key: string) => { items.delete(key) },
  }
}

afterEach(() => musicPicks.clear())

describe('music choice across results and history', () => {
  it('publishes immutable snapshots after mutable legacy edits and clears them on a new run', () => {
    const store = new MusicPickStore()
    const edited = { ...savedPick }
    const listener = vi.fn()
    store.subscribe('card-1', listener)
    store.set('card-1', edited)
    const first = store.getSnapshot('card-1')
    edited.volume = 0.9
    expect(first?.volume).toBe(0.45)
    store.set('card-1', edited)
    expect(store.getSnapshot('card-1')?.volume).toBe(0.9)
    store.refreshPreview('track-1', 'https://music.test/new')
    expect(store.getSnapshot('card-1')?.preview).toBe('https://music.test/new')
    expect(listener).toHaveBeenCalledTimes(3)
    store.clear()
    expect(store.getSnapshot('card-1')).toBeNull()
    expect(listener).toHaveBeenCalledTimes(4)
  })
  it('restores an older saved choice with default volumes and the same clip key', () => {
    const storage = memory()
    const key = musicStoreKey('run-1', 'candidate-1', 'card-1')
    storage.items.set(key, JSON.stringify({ id: 'track-1', artist: 'Artist', title: 'Song' }))

    restoreMusicPick(storage, 'card-1', 'run-1', 'candidate-1')
    expect(musicPicks.get('card-1')).toEqual({
      id: 'track-1', artist: 'Artist', title: 'Song', volume: 0.6, clipVolume: 1,
    })
    expect(musicStoreKey('run-1', '', 'card-1')).toBe('peakclip:music:run-1:card-1')
  })

  it('keeps an active edit when a stored choice is restored for the same card', () => {
    const storage = memory()
    storage.items.set(musicStoreKey('run-1', 'candidate-1', 'card-1'), JSON.stringify(savedPick))
    const active = { ...savedPick, start: 9 }
    setMusicPick('card-1', active)

    restoreMusicPick(storage, 'card-1', 'run-1', 'candidate-1')
    expect(musicPicks.get('card-1')).toBe(active)
  })

  it('persists the selected fragment and removes it when the track is cleared', () => {
    const storage = memory()
    const key = musicStoreKey('run-1', 'candidate-1', 'card-1')
    setMusicPick('card-1', savedPick)
    persistMusicPick(storage, 'run-1', 'candidate-1', 'card-1', savedPick)
    expect(JSON.parse(storage.items.get(key)!)).toEqual(savedPick)

    setMusicPick('card-1', null)
    persistMusicPick(storage, 'run-1', 'candidate-1', 'card-1', null)
    expect(musicPicks.has('card-1')).toBe(false)
    expect(storage.items.has(key)).toBe(false)
  })

  it('continues without disk storage when a browser denies access or saved JSON is broken', () => {
    const denied = {
      getItem: () => { throw new Error('denied') },
      setItem: () => { throw new Error('denied') },
      removeItem: () => { throw new Error('denied') },
    }
    expect(() => restoreMusicPick(denied, 'card-1', 'run-1', 'candidate-1')).not.toThrow()
    setMusicPick('card-1', savedPick)
    expect(() => persistMusicPick(denied, 'run-1', 'candidate-1', 'card-1', savedPick)).not.toThrow()
    expect(musicPicks.get('card-1')).toBe(savedPick)

    const storage = memory()
    storage.items.set(musicStoreKey('run-2', 'candidate-2', 'card-2'), '{broken')
    restoreMusicPick(storage, 'card-2', 'run-2', 'candidate-2')
    expect(musicPicks.has('card-2')).toBe(false)
  })
})
