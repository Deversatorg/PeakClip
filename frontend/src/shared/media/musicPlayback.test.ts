// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { MusicPlaybackAdapter } from './musicPlayback'

class FakeAudio extends EventTarget {
  preload = ''
  src = ''
  currentTime = 0
  volume = 1
  paused = true
  play = vi.fn(() => {
    this.paused = false
    return Promise.resolve()
  })
  pause = vi.fn(() => { this.paused = true })
}

function setup() {
  const audio = new FakeAudio()
  const onStop = vi.fn()
  const onFrame = vi.fn()
  const onPreviewError = vi.fn()
  vi.stubGlobal('Audio', vi.fn(function AudioStub() { return audio }))
  vi.stubGlobal('requestAnimationFrame', vi.fn(() => 41))
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  const adapter = new MusicPlaybackAdapter({ onStop, onFrame, onPreviewError })
  const card = document.createElement('article')
  return { adapter, audio, card, onStop, onFrame, onPreviewError }
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('shares one audio element, plays a track, and toggles the same track off', () => {
  const state = setup()
  const audio = state.adapter.listen({ card: state.card, trackId: 'track-a', url: '/preview' })
  expect(audio).toBe(state.audio)
  expect(state.adapter.getAudio()).toBe(state.audio)
  expect(Audio).toHaveBeenCalledTimes(1)
  expect(state.audio.src).toBe('/preview')
  expect(state.audio.currentTime).toBe(0)
  expect(state.audio.play).toHaveBeenCalledTimes(1)
  expect(state.adapter.listen({ card: state.card, trackId: 'track-a', url: '/preview' })).toBeNull()
  expect(state.adapter.mode).toBeNull()
  expect(state.onStop).toHaveBeenLastCalledWith(state.card)
})

it('ends fragments at the cutoff and routes playback events to callbacks', () => {
  const state = setup()
  const audio = state.adapter.cue({
    card: state.card, trackId: 'track-b', mode: 'solo', url: '/audio', start: 12,
    stopAt: 18, volume: 0.7, full: true,
  })
  expect(audio).toBe(state.audio)
  expect(state.adapter.full).toBe(true)
  expect(state.audio.currentTime).toBe(12)
  expect(state.audio.volume).toBe(0.7)
  state.audio.dispatchEvent(new Event('playing'))
  expect(state.onFrame).toHaveBeenCalledTimes(1)
  state.audio.currentTime = 18
  state.audio.dispatchEvent(new Event('timeupdate'))
  expect(state.adapter.mode).toBeNull()
  expect(state.audio.pause).toHaveBeenCalled()
  state.audio.dispatchEvent(new Event('error'))
  expect(state.onPreviewError).toHaveBeenCalledTimes(1)
})

it('restores the player and removes listeners and pending timer on stop', async () => {
  vi.useFakeTimers()
  const state = setup()
  const player = document.createElement('video')
  Object.defineProperties(player, {
    volume: { value: 0.8, writable: true, configurable: true },
    currentTime: { value: 0, writable: true, configurable: true },
    play: { value: vi.fn(() => Promise.resolve()), configurable: true },
  })
  const removeListener = vi.spyOn(player, 'removeEventListener')
  const audio = state.adapter.cue({
    card: state.card, trackId: 'track-c', mode: 'try', url: '/audio', start: 4,
    stopAt: 10, volume: 0.5,
  })
  state.adapter.tryOnPlayer({ card: state.card, player, audio, startAt: 2, lead: 3, clipVolume: 0.2 })
  expect(player.volume).toBe(0.2)
  expect(player.currentTime).toBe(2)
  expect(player.play).toHaveBeenCalledOnce()
  expect(state.adapter.enterTimer).not.toBe(0)
  state.adapter.stop()
  expect(player.volume).toBe(0.8)
  expect(removeListener).toHaveBeenCalledWith('pause', expect.any(Function))
  expect(removeListener).toHaveBeenCalledWith('ended', expect.any(Function))
  expect(removeListener).toHaveBeenCalledWith('timeupdate', expect.any(Function))
  expect(state.adapter.player).toBeNull()
  expect(state.adapter.enterTimer).toBe(0)
  expect(cancelAnimationFrame).toHaveBeenCalledWith(41)
  await vi.runAllTimersAsync()
  expect(audio.play).not.toHaveBeenCalled()
  player.dispatchEvent(new Event('pause'))
  expect(state.onStop).toHaveBeenCalledTimes(1)
})

it('starts the fragment after its lead and applies live volume changes', async () => {
  vi.useFakeTimers()
  const state = setup()
  const player = document.createElement('video')
  Object.defineProperties(player, {
    volume: { value: 0.6, writable: true, configurable: true },
    currentTime: { value: 0, writable: true, configurable: true },
    play: { value: vi.fn(() => Promise.resolve()), configurable: true },
  })
  const audio = state.adapter.cue({
    card: state.card, trackId: 'track-d', mode: 'try', url: '/audio', start: 5,
    stopAt: 11, volume: 0.4,
  })
  state.adapter.tryOnPlayer({ card: state.card, player, audio, startAt: 3, lead: 1.5, clipVolume: 0.25 })
  state.adapter.setMusicVolume(0.9)
  state.adapter.setClipVolume(0.3)
  expect(audio.volume).toBe(0.9)
  expect(player.volume).toBe(0.3)
  await vi.advanceTimersByTimeAsync(1500)
  expect(audio.play).toHaveBeenCalledOnce()
})

it('stops the soundtrack when the clip pauses', () => {
  const state = setup()
  const player = document.createElement('video')
  Object.defineProperties(player, {
    volume: { value: 0.75, writable: true, configurable: true },
    currentTime: { value: 0, writable: true, configurable: true },
    play: { value: vi.fn(() => Promise.resolve()), configurable: true },
  })
  const audio = state.adapter.cue({ card: state.card, trackId: 'track-e', mode: 'try',
    url: '/audio', start: 2, stopAt: 8, volume: 0.5 })
  state.adapter.tryOnPlayer({ card: state.card, player, audio, startAt: 0,
    lead: 1, clipVolume: 0.25 })
  player.dispatchEvent(new Event('pause'))
  expect(state.adapter.mode).toBeNull()
  expect(player.volume).toBe(0.75)
  expect(audio.pause).toHaveBeenCalled()
  expect(state.onStop).toHaveBeenCalledOnce()
})

it('starts music without a clip player immediately after the timer', async () => {
  vi.useFakeTimers()
  const state = setup()
  const audio = state.adapter.cue({ card: state.card, trackId: 'track-f', mode: 'try',
    url: '/audio', start: 1, stopAt: 5, volume: 0.5 })
  state.adapter.tryOnPlayer({ card: state.card, player: null, audio, startAt: 0,
    lead: 2, clipVolume: 0.25 })
  await vi.advanceTimersByTimeAsync(0)
  expect(audio.play).toHaveBeenCalledOnce()
})
