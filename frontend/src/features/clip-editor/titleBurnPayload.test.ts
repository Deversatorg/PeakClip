import { describe, expect, it, vi } from 'vitest'
import { createTitleBurnPayload } from './titleBurnPayload'

describe('title burn payload', () => {
  it('reads the title profile again after asynchronous music lookup', async () => {
    const card = document.createElement('article')
    card.dataset.clipKey = 'clip-key'
    const calls: string[] = []
    let profile = 'before'
    let finishMusic!: () => void
    const musicReady = new Promise<void>(resolve => { finishMusic = resolve })
    const payload = createTitleBurnPayload({
      validUrl: url => { calls.push('valid'); return typeof url === 'string' && url.startsWith('/files/') },
      profile: () => { calls.push('profile'); return profile },
      style: key => { calls.push(`style:${key}`); return { size: 1.4 } },
      grade: key => { calls.push(`grade:${key}`); return { brightness: 0.2 } },
      music: async () => { calls.push('music'); await musicReady; return { track: 'one' } },
      footage: () => { calls.push('footage'); return null },
      subtitles: () => { calls.push('subtitles'); return undefined },
    })(card, { clipUrl: '/files/%D0%BA%D0%BB%D0%B8%D0%BF.mp4',
      links: { verticalUrl: 'bad', subtitleUrl: '/files/sub.ass' }, title: 'Title' })

    expect(calls).toEqual(['valid', 'valid', 'profile', 'style:clip-key', 'grade:clip-key', 'music'])
    profile = 'after'
    finishMusic()
    expect(await payload).toEqual({
      clip_url: '/files/клип.mp4', vertical_url: null, subtitle_url: '/files/sub.ass',
      new_title: 'Title', subtitle_style: 'before', title_style: { size: 1.4 },
      color_grade: { brightness: 0.2 }, music: { track: 'one' }, footage: null,
      subtitles: undefined, title_profile: 'after',
    })
    expect(calls.slice(-3)).toEqual(['footage', 'subtitles', 'profile'])
  })

  it('stops before reading editor state when the clip URL cannot be decoded', async () => {
    const card = document.createElement('article')
    const read = vi.fn()
    const payload = createTitleBurnPayload({
      validUrl: read, profile: read, style: read, grade: read,
      music: read, footage: read, subtitles: read,
    })
    await expect(payload(card, { clipUrl: '%', links: null, title: 'Title' })).rejects.toThrow(URIError)
    expect(read).not.toHaveBeenCalled()
  })
})
