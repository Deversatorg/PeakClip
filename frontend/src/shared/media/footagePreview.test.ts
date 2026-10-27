// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import type { FootagePick } from './footage'
import { FootagePreviewAdapter } from './footagePreview'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function setup(pick: FootagePick) {
  const box = document.createElement('div')
  box.classList.add('has-footage')
  const player = document.createElement('video')
  const canvas = document.createElement('canvas')
  const video = document.createElement('video')
  Object.defineProperties(canvas, {
    clientWidth: { value: 320 },
    clientHeight: { value: 480 },
  })
  Object.defineProperties(player, {
    readyState: { value: 2, configurable: true },
    videoWidth: { value: 720, configurable: true },
    videoHeight: { value: 1280, configurable: true },
    paused: { value: true, configurable: true },
    ended: { value: false, configurable: true },
    currentTime: { value: 3, writable: true, configurable: true },
  })
  Object.defineProperties(video, {
    readyState: { value: 0, configurable: true },
    videoWidth: { value: 0, configurable: true },
    videoHeight: { value: 0, configurable: true },
    paused: { value: true, configurable: true },
    currentTime: { value: 0, writable: true, configurable: true },
    duration: { value: 20, configurable: true },
    load: { value: vi.fn(), configurable: true },
    play: { value: vi.fn().mockResolvedValue(undefined), configurable: true },
    pause: { value: vi.fn(), configurable: true },
  })
  const calls: unknown[][] = []
  const context = {
    setTransform: vi.fn(), fillRect: vi.fn(), drawImage: vi.fn((...args: unknown[]) => calls.push(args)),
    save: vi.fn(), beginPath: vi.fn(), rect: vi.fn(), clip: vi.fn(), restore: vi.fn(),
    fillStyle: '', filter: 'none',
  }
  vi.spyOn(canvas, 'getContext').mockReturnValue(context as unknown as CanvasRenderingContext2D)
  vi.stubGlobal('requestAnimationFrame', vi.fn(() => 31))
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  let currentPick: FootagePick | null = pick
  const adapter = new FootagePreviewAdapter({
    box, player, canvas, video,
    getPick: () => currentPick,
    getGradeFilter: () => 'sepia(0.2)',
    thumbUrl: id => `/thumb/${id}`,
  })
  return { adapter, box, player, canvas, video, context, calls, setPick: (next: FootagePick | null) => { currentPick = next } }
}

const pick: FootagePick = {
  id: 'one', position: 'bottom', share: 0.4, focus: 0.5, start: 2,
  volume: 0.6, scale: 1, duration: 20, ready: true,
}

it('draws composited bands with DPR sizing, clip-only grade, and synchronized footage time', () => {
  vi.stubGlobal('devicePixelRatio', 2)
  const state = setup(pick)
  state.adapter.update()

  expect(state.video.dataset.src).toBe('/api/footage/one/preview')
  expect(state.video.volume).toBeCloseTo(0.6)
  expect(state.video.muted).toBe(false)
  expect(state.canvas.width).toBe(640)
  expect(state.canvas.height).toBe(960)
  expect(state.context.fillRect).toHaveBeenCalledWith(0, 0, 320, 480)
  expect(state.context.filter).toBe('none')
  expect(state.calls[0]?.[0]).toBe(state.player)
  expect(state.video.currentTime).toBe(5)
  state.adapter.dispose()
})

it('uses catch-up playback while playing and stops its RAF when paused', () => {
  const state = setup(pick)
  Object.defineProperty(state.player, 'paused', { value: false, configurable: true })
  state.video.currentTime = 4.5
  state.adapter.update()
  expect(state.video.playbackRate).toBeGreaterThan(1)
  expect(requestAnimationFrame).toHaveBeenCalledTimes(1)

  Object.defineProperty(state.player, 'paused', { value: true, configurable: true })
  state.player.dispatchEvent(new Event('pause'))
  expect(cancelAnimationFrame).toHaveBeenCalledWith(31)
  state.adapter.dispose()
})

it('clears its source and removes media listeners and pending frame on disposal', () => {
  const state = setup(pick)
  Object.defineProperty(state.player, 'paused', { value: false, configurable: true })
  state.adapter.update()
  state.setPick(null)
  state.adapter.update()
  expect(state.video.getAttribute('src')).toBeNull()
  expect(state.video.load).toHaveBeenCalledOnce()
  state.adapter.dispose()

  const drawCount = state.context.fillRect.mock.calls.length
  state.player.dispatchEvent(new Event('timeupdate'))
  expect(state.context.fillRect).toHaveBeenCalledTimes(drawCount)
  expect(cancelAnimationFrame).toHaveBeenCalled()
})

it('holds the last video frame while seeking and drops it when the footage changes', () => {
  const state = setup(pick)
  const frameDraw = vi.fn()
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    drawImage: frameDraw,
  } as unknown as CanvasRenderingContext2D)
  Object.defineProperties(state.video, {
    readyState: { value: 2, configurable: true },
    videoWidth: { value: 480, configurable: true },
    videoHeight: { value: 640, configurable: true },
    seeking: { value: false, configurable: true },
  })
  state.adapter.update()
  expect(frameDraw).toHaveBeenCalledWith(state.video, 0, 0)
  const cachedFrame = state.calls.find(args => args[0] instanceof HTMLCanvasElement)?.[0]
  expect(cachedFrame).toBeInstanceOf(HTMLCanvasElement)

  Object.defineProperty(state.video, 'seeking', { value: true, configurable: true })
  state.adapter.draw()
  expect(state.calls.at(-1)?.[0]).toBe(cachedFrame)

  const beforeChange = state.calls.length
  state.setPick({ ...pick, id: 'two' })
  state.adapter.update()
  expect(state.calls.slice(beforeChange).every(args => args[0] !== cachedFrame)).toBe(true)
  state.adapter.dispose()
})
