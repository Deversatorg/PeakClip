// @vitest-environment node
import { expect, it } from 'vitest'
import { clock } from './clock'

// Время на графике пиков и в списке моментов. До 6.6г-г2 его держал только
// срез 12 стенда compare:legacy.

it('минуты без ведущего нуля, пока нет часов; с часами — две цифры', () => {
  expect(clock(125)).toBe('2:05')
  expect(clock(3725)).toBe('1:02:05')
  expect(clock(36000)).toBe('10:00:00')
})

it('готовая строка со временем остаётся как есть, мусор и минус — ноль', () => {
  expect(clock('1:30')).toBe('1:30')
  expect(clock('abc')).toBe('0:00')
  expect(clock(-5)).toBe('0:00')
  expect(clock(59.6)).toBe('1:00')
})
