// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { forceDownload } from './download.js'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('forceDownload', () => {
  it('checks one byte, cancels the body and lets the browser download the file', async () => {
    const cancel = vi.fn(async () => {})
    const fetch = vi.fn().mockResolvedValue({ ok: true, body: { cancel } })
    vi.stubGlobal('fetch', fetch)
    let clicked: { href: string; download: string; target: string } | undefined
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked = { href: this.href, download: this.download, target: this.target }
    })

    expect(await forceDownload('https://storage.example/clip.mp4', 'Мой клип.mp4')).toBe(true)
    expect(fetch).toHaveBeenCalledWith('https://storage.example/clip.mp4', {
      headers: { Range: 'bytes=0-0' }, signal: expect.any(AbortSignal),
    })
    expect(cancel).toHaveBeenCalledOnce()
    expect(clicked).toEqual({ href: 'https://storage.example/clip.mp4',
      download: 'Мой клип.mp4', target: '' })
  })

  it('keeps the browser on the page when the storage refuses the file', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 403 }))
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    vi.spyOn(console, 'warn').mockImplementation(() => {})

    expect(await forceDownload('https://storage.example/expired.mp4', 'clip.mp4')).toBe(false)
    expect(click).not.toHaveBeenCalled()
  })

  it('still hands the link to the browser when the check itself fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    let clicked: string | undefined
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked = this.href
    })

    expect(await forceDownload('https://storage.example/attachment.mp4', 'clip.mp4')).toBe(true)
    expect(clicked).toBe('https://storage.example/attachment.mp4')
  })
})
