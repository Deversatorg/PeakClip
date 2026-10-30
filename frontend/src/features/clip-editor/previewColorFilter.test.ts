import { expect, it } from 'vitest'
import { previewColorFilter } from './previewColorFilter'

const live = { brightness: 0.2, contrast: 1, saturation: 1, gamma: 1 }
const baked = JSON.stringify({ brightness: 0.2, contrast: 1, saturation: 1, gamma: 1 })

it('applies only the difference from color already baked into the active file', () => {
  expect(previewColorFilter(live, { bakedGrade: baked, cleanBase: false }))
    .toContain('brightness(1.000)')
  expect(previewColorFilter(live, { bakedGrade: baked, cleanBase: true }))
    .toContain('brightness(1.200)')
})

it('uses the initial file baseline until the keyed snapshot arrives', () => {
  expect(previewColorFilter(live, { bakedGrade: undefined, cleanBase: false }, baked))
    .toContain('brightness(1.000)')
  expect(previewColorFilter(null, { bakedGrade: null, cleanBase: false })).toBe('')
})
