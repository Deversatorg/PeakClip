import { expect, it } from 'vitest'
import { burnTicker } from './burnTicker'

it('the clock counts minutes and seconds, silences the live region, and stops once', () => {
  let now = 1000
  const ticks: (() => void)[] = []
  const stopped: unknown[] = []
  const el = document.createElement('p')
  el.setAttribute('aria-live', 'assertive')
  const stop = burnTicker(el, 'Вшиваю…', { now: () => now, every: fn => ticks.push(fn), stop: id => stopped.push(id) })
  expect(el.textContent).toBe('Вшиваю… 0:00')
  expect(el.getAttribute('aria-live')).toBe('off')
  now += 65_400
  ticks[0]!()
  expect(el.textContent).toBe('Вшиваю… 1:05')
  stop()
  stop()
  expect(stopped).toEqual([1])
  expect(el.getAttribute('aria-live'), 'the outcome is announced again').toBe('assertive')
})

it('a status line without aria-live gets polite back; no line — nothing to tick', () => {
  const el = document.createElement('p')
  const stop = burnTicker(el, 'X', { now: () => 0, every: () => 7, stop: () => {} })
  stop()
  expect(el.getAttribute('aria-live')).toBe('polite')
  expect(() => burnTicker(null, 'X')()).not.toThrow()
})
