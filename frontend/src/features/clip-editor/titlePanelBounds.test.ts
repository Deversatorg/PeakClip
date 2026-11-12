// @vitest-environment node
import { expect, it } from 'vitest'
import { titleDurationBounds } from './titlePanelBounds'

// Ручка «Держится в кадре»; со старым titleDurationBounds сверяет срез 17 стенда.

it('the ceiling is the clip length rounded up to the slider step, within the settings', () => {
  expect(titleDurationBounds(null, 4.2)).toEqual({ min: 0.5, max: 4.5 })
  expect(titleDurationBounds(null, 30)).toEqual({ min: 0.5, max: 8 })
  expect(titleDurationBounds({ bounds: { duration: { min: 1, max: 12 } } }, 10.1)).toEqual({ min: 1, max: 10.5 })
  expect(titleDurationBounds({ bounds: { duration: { max: 3 } } }, 10)).toEqual({ min: 0.5, max: 3 })
})

it('no length, a length below the floor or broken settings — the old 8 s within the settings', () => {
  expect(titleDurationBounds(null, '')).toEqual({ min: 0.5, max: 8 })
  expect(titleDurationBounds(null, 'x')).toEqual({ min: 0.5, max: 8 })
  expect(titleDurationBounds(null, 0.5)).toEqual({ min: 0.5, max: 8 })
  // Настройки разрешают больше 8 с, а длины клипа нет — всё равно 8 (до 6.6г-г2 — только срез 17).
  expect(titleDurationBounds({ bounds: { duration: { max: 12 } } }, '')).toEqual({ min: 0.5, max: 8 })
  expect(titleDurationBounds({ bounds: { duration: { min: 2, max: 6 } } }, 1)).toEqual({ min: 2, max: 6 })
  expect(titleDurationBounds({ bounds: null }, 3)).toEqual({ min: 0.5, max: 3 })
  expect(titleDurationBounds({ bounds: { duration: 0 } }, 3)).toEqual({ min: 0.5, max: 3 })
  expect(titleDurationBounds(0, 3)).toEqual({ min: 0.5, max: 3 })
})
