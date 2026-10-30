import { parseColorGrade, previewFilter } from '../../colorGrade.js'
import type { ColorGrade } from './colorGradeStore'
import type { ColorPreviewSnapshot } from './colorPreviewStore'

/** Filter shared by the video element and the clip band drawn into footage canvas. */
export function previewColorFilter(
  values: Readonly<ColorGrade> | null | undefined,
  preview: Readonly<ColorPreviewSnapshot>,
  fallbackBaked?: string,
): string {
  if (!values) return ''
  const baked = preview.bakedGrade === undefined ? fallbackBaked : preview.bakedGrade
  return previewFilter(values, preview.cleanBase ? null : parseColorGrade(baked))
}
