// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { pinLanes } from './peakChart'
import { createPeakChartStore, selectedMoment } from './peakChartStore'

const moments = [{ index: 1, at: 300 }, { index: 2, at: 600 }, { index: 3, at: 900 }]

it('keeps the shown moments when a poll brings none; a new run starts empty', () => {
  const store = createPeakChartStore()
  store.setMoments(moments)
  store.setMoments([])
  store.setMoments(undefined)
  expect(store.getSnapshot().moments).toBe(moments)
  store.pin(2)
  store.reset('youtube')
  expect(store.getSnapshot()).toMatchObject({ moments: null, signal: null, pinned: null, source: 'youtube' })
})

it('ignores the same curve on every poll and drops a curve of fewer than two points', () => {
  const store = createPeakChartStore()
  const listener = vi.fn()
  store.subscribe(listener)
  store.setSignal({ duration: 600, values: [0.1, 0.5] })
  store.setSignal({ duration: 600, values: [0.1, 0.9] })
  expect(listener).toHaveBeenCalledOnce()
  store.setSignal({ duration: 700, values: [1] })
  expect(store.getSnapshot().signal).toBeNull()
})

it('steps between moments inside the list; the selection falls back to the first', () => {
  const store = createPeakChartStore()
  store.step(1)
  expect(store.getSnapshot().pinned).toBeNull()
  store.setMoments(moments)
  store.step(-1)
  expect(selectedMoment(store.getSnapshot())).toBe(0)
  store.step(1); store.step(1); store.step(1)
  expect(selectedMoment(store.getSnapshot())).toBe(2)
  store.pin(7)
  expect(selectedMoment(store.getSnapshot())).toBe(0)
})

it('asks the clip port about the moment itself, not its position', () => {
  const store = createPeakChartStore()
  const port = { hasClip: vi.fn(() => true), openClip: vi.fn() }
  expect(store.hasClip(0)).toBe(false)
  store.setPort(port)
  store.setMoments(moments)
  expect(store.hasClip(1)).toBe(true)
  store.openClip(2)
  expect(port.hasClip).toHaveBeenCalledWith(moments[1])
  expect(port.openClip).toHaveBeenCalledWith(moments[2])
  store.openClip(9)
  expect(port.openClip).toHaveBeenCalledOnce()
})

it('pin lanes: close numbers climb a row, at most three rows', () => {
  expect(pinLanes([10, 100, 200])).toEqual({ lanes: [0, 0, 0], count: 1 })
  expect(pinLanes([100, 110, 90])).toEqual({ lanes: [1, 2, 0], count: 3 })
  // Fourth number with every row taken goes where the neighbour is furthest.
  expect(pinLanes([0, 5, 10, 15]).lanes[3]).toBe(0)
})

it('a page lets go only of its own port; letting go asks the button to look again', () => {
  const store = createPeakChartStore()
  const next = { hasClip: vi.fn(() => true), openClip: vi.fn() }
  const gone = { hasClip: vi.fn(() => true), openClip: vi.fn() }
  store.setMoments(moments)
  store.setPort(next)
  const clips = store.getSnapshot().clips
  store.releasePort(gone)
  expect(store.getSnapshot().clips, 'not its port — nothing changed').toBe(clips)
  expect(store.hasClip(0)).toBe(true)
  store.releasePort(next)
  expect(store.getSnapshot().clips).toBe(clips + 1)
  expect(store.hasClip(0)).toBe(false)
  store.openClip(0)
  expect(next.openClip).not.toHaveBeenCalled()
  expect(gone.hasClip).not.toHaveBeenCalled()
})
