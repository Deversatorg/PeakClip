import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { StrictMode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import FootageComposite from './FootageComposite'
import { colorGradeStore } from './colorGradeStore'
import { colorPreviewStore } from './colorPreviewStore'

const observers: ResizeObserverMock[] = []
class ResizeObserverMock {
  callback: ResizeObserverCallback
  disconnect = vi.fn()
  observe = vi.fn()
  unobserve = vi.fn()
  constructor(callback: ResizeObserverCallback) { this.callback = callback; observers.push(this) }
}

function makePlayer() {
  const player = document.createElement('video')
  let paused = true
  const ended = false
  Object.defineProperties(player, {
    paused: { configurable: true, get: () => paused },
    ended: { configurable: true, get: () => ended },
    duration: { configurable: true, value: 20 },
    currentTime: { configurable: true, writable: true, value: 5 },
  })
  player.play = vi.fn(() => { paused = false; player.dispatchEvent(new Event('play')); return Promise.resolve() })
  player.pause = vi.fn(() => { paused = true; player.dispatchEvent(new Event('pause')) })
  return player
}

beforeEach(() => {
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {})
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  observers.length = 0
})

describe('FootageComposite', () => {
  it('renders accessible footage, canvas, and controls with the legacy classes', () => {
    const player = makePlayer()
    const { container } = render(<FootageComposite player={player} formatTime={(seconds: number) => `T${seconds}`}
      canHearFootage={() => true} onFrame={() => {}} onVideoError={() => {}} />)
    const footage = container.querySelector<HTMLVideoElement>('.clip__footage')!
    expect(footage.muted).toBe(true)
    expect(footage).toHaveAttribute('loop')
    expect(footage).toHaveAttribute('playsinline')
    expect(footage).toHaveAttribute('preload', 'auto')
    expect(footage).toHaveAttribute('tabindex', '-1')
    expect(footage).toHaveAttribute('aria-hidden', 'true')
    expect(container.querySelector('.clip__composite')).toHaveAttribute('aria-hidden', 'true')
    expect(container.querySelector('.clip__compbar')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Смотреть' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Без звука' })).toHaveAttribute('aria-pressed', 'false')
    expect(container.querySelector('.clip__comptime')).toHaveTextContent('T5 / T20')
    expect(container.querySelector('.clip__compseek')).toHaveValue('250')
  })

  it('controls playback, seeking, mute state, frame updates, and video errors', () => {
    const player = makePlayer()
    const onFrame = vi.fn()
    const onVideoError = vi.fn()
    const canHearFootage = vi.fn(video => !video.muted)
    const { container } = render(<FootageComposite player={player} formatTime={String} canHearFootage={canHearFootage}
      onFrame={onFrame} onVideoError={onVideoError} />)

    fireEvent.click(screen.getByRole('button', { name: 'Смотреть' }))
    expect(player.play).toHaveBeenCalledOnce()
    expect(screen.getByRole('button', { name: 'Пауза' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Без звука' }))
    expect(player.muted).toBe(true)
    expect(container.querySelector('.clip__compmute')).toHaveAttribute('aria-pressed', 'true')

    fireEvent.change(container.querySelector('.clip__compseek')!, { target: { value: '500' } })
    expect(player.currentTime).toBe(10)
    expect(onFrame).toHaveBeenCalled()
    fireEvent.error(container.querySelector('.clip__footage')!)
    expect(onVideoError).toHaveBeenCalledOnce()
    fireEvent(player, new Event('volumechange'))
    expect(canHearFootage).toHaveBeenCalledWith(player)
    expect(container.querySelector<HTMLVideoElement>('.clip__footage')!.muted).toBe(true)
  })

  it('observes the preview size and removes listeners, observer, and footage source on cleanup', () => {
    vi.stubGlobal('ResizeObserver', ResizeObserverMock)
    const player = makePlayer()
    const previewBox = document.createElement('div')
    previewBox.append(player)
    document.body.append(previewBox)
    const removeListener = vi.spyOn(player, 'removeEventListener')
    const { container, unmount } = render(<FootageComposite player={player} formatTime={String}
      canHearFootage={() => true} onFrame={() => {}} onVideoError={() => {}} />)
    const footage = container.querySelector('.clip__footage')
    const pause = vi.mocked(HTMLMediaElement.prototype.pause)
    const load = vi.mocked(HTMLMediaElement.prototype.load)
    expect(observers.at(-1)!.observe).toHaveBeenCalledWith(previewBox)
    unmount()
    expect(observers.at(-1)!.disconnect).toHaveBeenCalledOnce()
    expect(removeListener).toHaveBeenCalledWith('timeupdate', expect.any(Function))
    expect(pause).toHaveBeenCalledOnce()
    expect(footage).not.toHaveAttribute('src')
    expect(load).toHaveBeenCalledOnce()
    previewBox.remove()
  })

  it('leaves one live set of media listeners after a StrictMode remount', () => {
    vi.stubGlobal('ResizeObserver', ResizeObserverMock)
    const player = makePlayer()
    const box = document.createElement('div')
    box.append(player)
    document.body.append(box)
    const add = vi.spyOn(player, 'addEventListener')
    const remove = vi.spyOn(player, 'removeEventListener')
    const { unmount } = render(<StrictMode><FootageComposite player={player} formatTime={String}
      canHearFootage={() => true} onFrame={() => {}} onVideoError={() => {}} /></StrictMode>)
    expect(add.mock.calls.filter(([name]) => name === 'timeupdate')).toHaveLength(2)
    expect(remove.mock.calls.filter(([name]) => name === 'timeupdate')).toHaveLength(1)
    expect(observers).toHaveLength(2)
    expect(observers[0]!.disconnect).toHaveBeenCalledOnce()
    expect(observers[1]!.disconnect).not.toHaveBeenCalled()
    unmount()
    expect(remove.mock.calls.filter(([name]) => name === 'timeupdate')).toHaveLength(2)
    expect(observers[1]!.disconnect).toHaveBeenCalledOnce()
    box.remove()
  })

  it('redraws the paused frame when its own card color or clean-master mode changes', () => {
    const player = makePlayer()
    const onFrame = vi.fn()
    const { unmount } = render(<FootageComposite domKey="clip-a" player={player} formatTime={String}
      canHearFootage={() => true} onFrame={onFrame} onVideoError={() => {}} />)
    onFrame.mockClear()
    colorGradeStore.set('clip-a', { brightness: 0.2, contrast: 1, saturation: 1, gamma: 1 })
    expect(onFrame).toHaveBeenCalledOnce()
    colorPreviewStore.setCleanBase('clip-a', true)
    expect(onFrame).toHaveBeenCalledTimes(2)
    colorGradeStore.set('clip-b', { brightness: 0.4, contrast: 1, saturation: 1, gamma: 1 })
    expect(onFrame).toHaveBeenCalledTimes(2)
    unmount()
    colorGradeStore.change('clip-a', 'brightness', 0.3)
    expect(onFrame).toHaveBeenCalledTimes(2)
    colorGradeStore.clear(); colorPreviewStore.clearAll()
  })
})
