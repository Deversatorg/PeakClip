import { colorDefaults, parseColorGrade } from '../../colorGrade'
import type { ColorGrade, ColorGradeStore } from './colorGradeStore'

type GradeStore = Pick<ColorGradeStore, 'has' | 'get' | 'set'>

/** Initialize once: a retained card keeps its local grade. */
export function ensureColorGrade(
  store: GradeStore, key: string, metadata: unknown, initial: unknown = null,
): Readonly<ColorGrade> | null | undefined {
  if (!store.has(key)) {
    const defaults = colorDefaults(metadata)
    if (!defaults) return null
    store.set(key, Object.assign(defaults, parseColorGrade(initial) || {}))
  }
  return store.get(key)
}

/** The selected MP4's baked grade becomes the new preview baseline. */
export function versionColorGrade(defaults: ColorGrade, raw: unknown): ColorGrade {
  return Object.assign({}, defaults, parseColorGrade(raw) || {})
}
