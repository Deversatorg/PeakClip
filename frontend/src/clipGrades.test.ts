import { describe, expect, it } from 'vitest'
import { GRADES, gradeLabel } from './clipGrades'

// Первый тест на TypeScript поверх старого JS: clipGrades.js не тронут,
// а его экспорты видны типам (allowJs).
describe('gradeLabel', () => {
  it('puts the digit in front of numeric grades', () => {
    expect(gradeLabel('2', 'Хороший')).toBe('2 · Хороший')
  })

  it('leaves the label of "invalid" as is', () => {
    expect(gradeLabel('invalid', 'Invalid · видео / звук сломаны')).toBe(
      'Invalid · видео / звук сломаны',
    )
  })
})

describe('GRADES', () => {
  it('keeps the dictionary key next to each step', () => {
    for (const [value, , key] of GRADES) {
      expect(key).toBe(`js_grade_${value}`)
    }
  })
})
