import { expect, it } from 'vitest'
import { colorDefaults, parseColorGrade, pickColorGrade, previewFilter } from './colorGrade.js'

it('copies server defaults and parses only finite color fields', () => {
  const defaults = { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }
  const metadata = { color_grade: { defaults } }
  const copy = colorDefaults(metadata)
  expect(copy).toEqual(defaults)
  expect(copy).not.toBe(defaults)
  expect(parseColorGrade('{"brightness":0.3,"contrast":"1.2","gamma":"bad"}'))
    .toEqual({ brightness: 0.3, contrast: 1.2 })
  expect(pickColorGrade({ brightness: 0.3, contrast: Infinity, saturation: 1 }))
    .toEqual({ brightness: 0.3, saturation: 1 })
})

it('previews the difference from the grade already baked into the MP4', () => {
  const baked = { brightness: 0.3, contrast: 1, saturation: 1, gamma: 1 }
  expect(previewFilter(baked, baked)).toBe('brightness(1.000) contrast(1.000) saturate(1.000)')
  expect(previewFilter({ ...baked, brightness: 0 }, baked)).toMatch(/^brightness\(0\.769\)/)
})
