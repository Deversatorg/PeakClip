// @vitest-environment node
import { expect, it } from 'vitest'
import { CHART_BASE, CHART_TOP, CLIP_MIN, chartMedian, chartPaths, chartY, clipWindows, momentLevels,
  momentSeconds, momentWindow, toSeconds } from './peakChart'

// Равенство со старым кодом до 6.6г-г2 держал срез 12 стенда compare:legacy;
// его ловушки закрыты здесь же, а остальное — замысел.

it('timecodes and numbers share one unit', () => {
  expect(toSeconds('1:50:00')).toBe(6600)
  expect(toSeconds('05:07')).toBe(307)
  expect(toSeconds(42.5)).toBe(42.5)
  expect(toSeconds('1:x')).toBe(0)
  expect(momentSeconds({ at: 90, time: '0:10' })).toBe(90)
  expect(momentSeconds({ time: '0:10' })).toBe(10)
})

it('levels are relative to the run, with a floor; no spread means equal markers', () => {
  expect(momentLevels([{ z: 2.6 }, { z: 2.9 }, { z: 2.75 }])).toEqual([0.28, 1, expect.closeTo(0.64, 5)])
  expect(momentLevels([{ z: 3 }, { z: 3 }])).toEqual([1, 1])
  expect(momentLevels([{ z: 1, mode: 'sequential' }, { z: 5, mode: 'sequential' }])).toEqual([1, 1])
})

it('the curve maps 0..1 into the chart band and needs two points', () => {
  expect(chartY(0)).toBe(CHART_BASE)
  expect(chartY(1)).toBe(CHART_TOP)
  expect(chartY(7)).toBe(CHART_TOP)
  expect(chartPaths([0.5])).toBeNull()
  expect(chartPaths([0, 1])?.line).toBe(`M0.00,${CHART_BASE.toFixed(2)} L1000.00,${CHART_TOP.toFixed(2)}`)
})

it('the typical level is the median, not the mean', () => {
  expect(chartMedian([0.1, 0.2, 0.9])).toBe(0.2)
  expect(chartMedian([0.1, 0.2, 0.3, 0.9])).toBeCloseTo(0.25)
  expect(chartMedian([])).toBe(0)
})

it('a clip window keeps a visible width and stays inside the chart', () => {
  const tiny = momentWindow({ at: 3600, span: 40 }, 4 * 3600)
  expect(tiny.w).toBe(CLIP_MIN)
  // Самое узкое окно — 4 единицы viewBox (~4px при ширине графика 1000);
  // до 6.6г-г2 это число держал только срез 12 стенда compare:legacy.
  expect(tiny.w).toBe(4)
  const atEnd = momentWindow({ from: 7000, to: 7200 }, 7200)
  expect(atEnd.x + atEnd.w).toBeLessThanOrEqual(1000)
  expect(clipWindows([{ at: 10, span: 10 }], 0)).toBe('')
})
