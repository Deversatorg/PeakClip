// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { StageMedia } from './stageMedia'

function makeVideo(preload: HTMLVideoElement['preload'] = 'none'): HTMLVideoElement {
  const video = document.createElement('video')
  video.preload = preload
  return video
}

describe('StageMedia', () => {
  beforeEach(() => {
    vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
    vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {})
  })

  it('leaves the previous video when switching to another one', () => {
    const onLeave = vi.fn()
    const media = new StageMedia(onLeave)
    const first = makeVideo()
    const second = makeVideo()
    Object.defineProperty(first, 'paused', { configurable: true, value: false })

    media.activate(first)
    media.activate(second)

    expect(first.pause).toHaveBeenCalledTimes(1)
    expect(onLeave).toHaveBeenCalledTimes(1)
    expect(media.active).toBe(second)
  })

  it('does not reload or leave when activating the same video', () => {
    const onLeave = vi.fn()
    const media = new StageMedia(onLeave)
    const video = makeVideo()

    media.activate(video)
    media.activate(video)

    expect(video.preload).toBe('metadata')
    expect(video.load).toHaveBeenCalledTimes(1)
    expect(video.pause).not.toHaveBeenCalled()
    expect(onLeave).not.toHaveBeenCalled()
  })

  it('pauses and clears the active video on close, and permits reactivation', () => {
    const onLeave = vi.fn()
    const media = new StageMedia(onLeave)
    const video = makeVideo()
    Object.defineProperty(video, 'paused', { configurable: true, value: false })

    media.activate(video)
    media.close()
    media.close()

    expect(video.pause).toHaveBeenCalledTimes(1)
    expect(onLeave).toHaveBeenCalledTimes(1)
    expect(media.active).toBeNull()

    media.activate(video)
    expect(video.load).toHaveBeenCalledTimes(1)
    expect(media.active).toBe(video)
  })

  it('leaves an existing preload mode unchanged', () => {
    const media = new StageMedia()
    const video = makeVideo('auto')

    media.activate(video)

    expect(video.preload).toBe('auto')
    expect(video.load).not.toHaveBeenCalled()
  })

  it('pause skips the native pause call when already paused but still notifies', () => {
    const onLeave = vi.fn()
    const media = new StageMedia(onLeave)
    const video = makeVideo()
    media.activate(video)

    media.pause()

    expect(video.pause).not.toHaveBeenCalled()
    expect(onLeave).toHaveBeenCalledTimes(1)
  })
})
