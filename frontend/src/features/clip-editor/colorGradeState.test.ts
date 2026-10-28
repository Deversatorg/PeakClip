import { expect, it } from 'vitest'
import { ColorGradeStore } from './colorGradeStore'
import { ensureColorGrade, versionColorGrade } from './colorGradeState'

const defaults = { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }
const metadata = { color_grade: { defaults } }

it('waits for metadata, then initializes a clip from its server grade', () => {
  const store = new ColorGradeStore()
  expect(ensureColorGrade(store, 'clip', null, { brightness: 0.3 })).toBeNull()
  expect(ensureColorGrade(store, 'clip', metadata, { brightness: 0.3 })).toEqual({
    ...defaults, brightness: 0.3,
  })
})

it('preserves a retained card edit when the server sends another grade', () => {
  const store = new ColorGradeStore()
  ensureColorGrade(store, 'clip', metadata)
  store.change('clip', 'brightness', 0.2)
  expect(ensureColorGrade(store, 'clip', metadata, { brightness: 0.4 })?.brightness).toBe(0.2)
})

it('fills missing active-version values from defaults without changing the defaults', () => {
  expect(versionColorGrade(defaults, { brightness: 0.3 })).toEqual({ ...defaults, brightness: 0.3 })
  expect(versionColorGrade(defaults, null)).toEqual(defaults)
  expect(defaults.brightness).toBe(0)
})
