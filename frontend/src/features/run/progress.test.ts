// @vitest-environment node
import { expect, it, vi } from 'vitest'
import serverRanges from '../../../test/fixtures/progress-ranges.json'
import { jobPhase, shouldWatchJob, canCancelJob, isTerminalJob } from './jobStatus'
import {
  STAGE_SPAN, PUBLICATION_STAGE_SPAN, barUpdate, creepValue, humanElapsed,
  progressCells, publicationProgress, stepClass, stepEnd, stepState,
} from './progress'

it('использует диапазоны сервера M; W01 — отдельной таблицей новой формы', () => {
  for (const [stage, span] of Object.entries(STAGE_SPAN)) {
    expect(span, stage).toEqual((serverRanges as Record<string, number[]>)[stage])
  }
  expect(STAGE_SPAN.cutting).toEqual([58, 100])
  expect(PUBLICATION_STAGE_SPAN.cutting).toEqual([58, 98])
  expect(PUBLICATION_STAGE_SPAN.publishing).toEqual([98, 99])
})

it.each([
  [{ stage: 'resolving' }, 3],
  [{ stage: 'scanning', scan: { done: 0, total: 10, messages: 0 } }, 6.7],
  [{ stage: 'scanning', scan: { done: 10, total: 10, messages: 0 } }, 40],
  [{ stage: 'scanning', scan: { done: 0, total: 0, messages: 0 } }, 40],
  [{ stage: 'refining', scan: { done: 2, total: 10, messages: 0, phase: 'refine' } }, 48],
  [{ stage: 'refining', scan: { done: 2, total: 10, messages: 0 } }, 55],
  [{ stage: 'cutting', cutting: { current: 2, total: 4 } }, 79],
  [{ stage: 'cutting', cutting: { current: 4, total: 4 } }, 100],
  [{ stage: 'unknown' }, 0],
] as const)('вычисляет конец текущего участка %#', (snapshot, end) => {
  expect(stepEnd(snapshot)).toBeCloseTo(end)
})

it('полоса не откатывается, а между ответами ползёт не дальше заданного края', () => {
  const first = barUpdate({ stage: 'cutting', percent: 58 }, 0)
  expect(first).toEqual({ target: 64, advance: 58 })
  const stale = barUpdate({ stage: 'scoring', percent: 42 }, 59)
  expect(stale).toEqual({ target: 44.7, advance: null })
  expect(creepValue(59, stale.target)).toBeNull()
  let shown = first.advance!
  vi.useFakeTimers()
  try {
    const timer = setInterval(() => { shown = creepValue(shown, first.target) ?? shown }, 1000)
    vi.advanceTimersByTime(30_000)
    clearInterval(timer)
    expect(shown).toBeGreaterThan(58)
    expect(shown).toBeLessThan(64)
    expect(creepValue(63.995, 64)).toBeNull()
  } finally {
    vi.useRealTimers()
  }
})

it.each([
  [-200, '0:00'], [0, '0:00'], [59_999, '0:59'],
  [60_000, '1:00'], [3_600_000, '1:00:00'], [3_661_000, '1:01:01'],
])('форматирует %i мс как %s', (ms, expected) => {
  expect(humanElapsed(ms)).toBe(expected)
})

it('при ошибке оставляет последний шаг; моменты подсвечивают уточнение', () => {
  const active = stepState('moments', 'scanning')
  expect(active.lastLive).toBe('moments')
  expect(stepClass(active.stage, 'refining')).toBe('active')
  const failed = stepState('error', active.lastLive)
  expect(stepClass(failed.stage, 'scanning')).toBe('done')
  expect(stepClass(failed.stage, 'refining')).toBe('active')
  expect(stepClass('unknown', 'scanning')).toBeNull()
  expect(stepClass('done', 'resolving')).toBe('done')
})

it('строит статистику в исходном порядке и читает язык только для сообщений', () => {
  const text = (key: string) => key
  const language = vi.fn(() => 'ru')
  expect(progressCells({ stage: 'cutting', vod: { duration: 125 },
    scan: { done: 3, total: 5, messages: 12345, phase: 'refine' },
    coverage: 0, cutting: { current: 1, total: 2, step: 'audio' },
  }, text, language)).toEqual([
    ['js_stream_dur', '2 js_min'], ['js_refined', '3 / 5'],
    ['js_msgs', (12345).toLocaleString('ru')], ['js_coverage', '0%'],
    ['js_clip', '1 / 2'], ['js_step', 'audio'],
  ])
  expect(language).toHaveBeenCalledOnce()
  language.mockClear()
  expect(progressCells({ stage: 'done', cutting: { current: 2, total: 2 } }, text, language)).toEqual([])
  expect(language).not.toHaveBeenCalled()
})

it.each([
  ['queued', 'active', true, false], ['running', 'active', true, false],
  ['publishing', 'active', true, false], ['done', 'terminal', false, true],
  ['error', 'terminal', false, true], ['cancelled', 'terminal', false, true],
  ['new-server-status', 'unknown', true, false], [null, 'unknown', true, false],
] as const)('классифицирует статус %s', (status, phase, watch, terminal) => {
  expect(jobPhase(status)).toBe(phase)
  expect(shouldWatchJob(status)).toBe(watch)
  expect(isTerminalJob(status)).toBe(terminal)
  expect(canCancelJob(status)).toBe(phase === 'active')
})

it('W01: новая форма ползёт к 98% на нарезке, старая — к 100%', () => {
  const last = { stage: 'cutting', percent: 97, cutting: { current: 4, total: 4 } }
  expect(stepEnd(last, PUBLICATION_STAGE_SPAN)).toBe(98)
  expect(barUpdate(last, 97, PUBLICATION_STAGE_SPAN).target).toBeCloseTo(97.9)
  expect(barUpdate(last, 97).target).toBeCloseTo(99.7)
})

it('W01: публикация держит 98–99%, другие статусы не трогает', () => {
  expect(publicationProgress('publishing', { stage: 'cutting', percent: 100 })).toEqual({ stage: 'publishing', percent: 99 })
  expect(publicationProgress('publishing', { stage: 'cutting', percent: 60 })).toEqual({ stage: 'publishing', percent: 98 })
  expect(publicationProgress('publishing', {})).toEqual({ stage: 'publishing', percent: 98 })
  const running = { stage: 'cutting', percent: 100 }
  expect(publicationProgress('running', running)).toBe(running)
})
