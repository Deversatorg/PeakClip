// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { burnedSubtitles, changeSubtitleState, normalizeSubState,
  parseSavedSubtitleState, subtitlePreferenceKey, subtitleStateFromVersion } from './subtitleModel'

describe('subtitle model', () => {
  it('normalizes saved choices without losing the explicit off state', () => {
    expect(normalizeSubState(null)).toEqual({ enabled: true, style: 'tiktok_classic', position: 'auto' })
    expect(normalizeSubState({ enabled: false, style: 'marker_box', position: 'top' }))
      .toEqual({ enabled: false, style: 'marker_box', position: 'top' })
    expect(normalizeSubState({ enabled: 0, style: 'unknown', position: 'left' }))
      .toEqual({ enabled: true, style: 'tiktok_classic', position: 'auto' })
    expect(parseSavedSubtitleState('{broken')).toBeNull()
    expect(parseSavedSubtitleState('{"enabled":false,"style":"neon_drop"}'))
      .toEqual({ enabled: false, style: 'neon_drop', position: 'auto' })
  })

  it('uses only the active version when deciding what is baked into the video', () => {
    const versions = [
      { active: false, subtitles: { style: 'neon_drop' } },
      { active: true, subtitles: { style: 'marker_box', position: 'middle' } },
    ]
    expect(burnedSubtitles(versions)).toEqual({ style: 'marker_box', position: 'middle' })
    expect(subtitleStateFromVersion(burnedSubtitles(versions), 'impact_caps'))
      .toEqual({ enabled: true, style: 'marker_box', position: 'middle' })
    expect(burnedSubtitles([{ active: true, subtitles: 'off' }])).toBe('off')
    expect(subtitleStateFromVersion('off', 'impact_caps'))
      .toEqual({ enabled: false, style: 'impact_caps', position: 'auto' })
    expect(subtitleStateFromVersion(null, 'impact_caps'))
      .toEqual({ enabled: true, style: 'impact_caps', position: 'auto' })
  })

  it('treats choosing a style or position as turning subtitles back on', () => {
    const off = { enabled: false, style: 'marker_box', position: 'bottom' } as const
    expect(changeSubtitleState(off, { kind: 'toggle' }).enabled).toBe(true)
    expect(changeSubtitleState(off, { kind: 'style', value: 'neon_drop' }))
      .toEqual({ enabled: true, style: 'neon_drop', position: 'bottom' })
    expect(changeSubtitleState(off, { kind: 'position', value: 'top' }))
      .toEqual({ enabled: true, style: 'marker_box', position: 'top' })
    expect(changeSubtitleState(off, { kind: 'style', value: 'bad' }).style).toBe('tiktok_classic')
  })

  it('keeps preferences scoped to the run and candidate', () => {
    expect(subtitlePreferenceKey('run-1', 'clip-2')).toBe('peakclip:subs:run-1:clip-2')
    expect(subtitlePreferenceKey('run-1', '')).toBe('')
    expect(subtitlePreferenceKey(null, 'clip-2')).toBe('')
  })
})
