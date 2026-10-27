// @vitest-environment node
import { describe, expect, it } from 'vitest'
import {
  activeDecorVersion,
  bakedDecorParts,
  DecorBaselineStore,
  firstUnbakedDecorPart,
  NO_DECOR,
  sameDecor,
  type DecorParts,
} from './decorModel'

const decorated: DecorParts = {
  title: { text: 'Title', style: { colour: '#fff' }, profile: 'profile-a' },
  subs: { style: 'marker_box', position: 'middle' },
  color: { brightness: 0.2 },
  music: ['track-a', 'local', 0, 20],
  footage: ['insert-a', 'bottom'],
}

describe('decoration baseline model', () => {
  it('selects the explicit active version before a stale active flag', () => {
    const flagged = { version_id: 'old', active: true, subtitles: 'off' }
    const selected = { version_id: 'new', active: false, subtitles: { style: 'marker_box' } }
    expect(activeDecorVersion({ active: 'new', versions: [flagged, selected] })).toBe(selected)
    expect(activeDecorVersion({ versions: [flagged, selected] })).toBe(flagged)
  })
  it('treats words clips with no active baked subtitles as a clean source', () => {
    expect(bakedDecorParts({ current: decorated, words: true, activeVersion: null })).toEqual(NO_DECOR)
    expect(bakedDecorParts({ current: decorated, words: true,
      activeVersion: { subtitles: null, music: true, footage: true } })).toEqual(NO_DECOR)
  })

  it('uses active subtitle metadata and preserves explicit off as distinct baked state', () => {
    const fromVersion = bakedDecorParts({ current: decorated, words: true, activeVersion: {
      subtitles: { style: 'neon_drop', position: 'top' }, title_off: true, music: true, footage: true,
    } })
    expect(fromVersion).toEqual({
      title: null,
      subs: { style: 'neon_drop', position: 'top' },
      color: decorated.color,
      music: decorated.music,
      footage: decorated.footage,
    })
    expect(bakedDecorParts({ current: decorated, words: true,
      activeVersion: { subtitles: 'off' } }).subs).toBeNull()
  })

  it('keeps older no-words subtitle controls out of baked subtitle inference', () => {
    expect(bakedDecorParts({ current: decorated, words: false,
      activeVersion: { subtitles: { style: 'neon_drop' }, music: false } })).toEqual({
      ...decorated,
      subs: null,
      music: null,
      footage: null,
    })
  })

  it('uses JSON serialization equality, including property order', () => {
    expect(sameDecor(decorated, { ...decorated })).toBe(true)
    expect(sameDecor(
      { ...decorated, title: { text: 'Title', profile: 'profile-a', style: { colour: '#fff' } } },
      decorated,
    )).toBe(false)
  })

  it('stores and compares per-key baselines and clears one or all entries', () => {
    const store = new DecorBaselineStore()
    expect(store.getUnbaked('clip-a', decorated)).toBeNull()
    store.set('clip-a', decorated)
    store.set('clip-b', NO_DECOR)
    expect(store.has('clip-a')).toBe(true)
    expect(store.get('clip-a')).toEqual(decorated)
    expect(store.getUnbaked('clip-a', { ...decorated, title: null })).toEqual({ ...decorated, title: null })
    store.clear('clip-a')
    expect(store.has('clip-a')).toBe(false)
    expect(store.has('clip-b')).toBe(true)
    store.clear()
    expect(store.has('clip-b')).toBe(false)
  })

  it('picks the first changed available panel in subtitle, title, color, music, footage order', () => {
    const available = new Set(['subs', 'title', 'color', 'music', 'footage'])
    expect(firstUnbakedDecorPart(decorated, NO_DECOR, available)).toBe('subs')
    expect(firstUnbakedDecorPart({ ...decorated, subs: null }, NO_DECOR, available)).toBe('title')
    expect(firstUnbakedDecorPart({ ...NO_DECOR, color: decorated.color }, NO_DECOR,
      new Set(['color']))).toBe('color')
    expect(firstUnbakedDecorPart(NO_DECOR, NO_DECOR, new Set(['subs']))).toBe('subs')
    expect(firstUnbakedDecorPart(NO_DECOR, NO_DECOR, new Set())).toBe('title')
  })
})
