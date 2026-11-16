// @vitest-environment node
import { expect, it } from 'vitest'
import {
  clipTabDefs, rgbaOf, subPositionLabel, subStyleLabel, tabSummaryOf, TAB_CLEAR, titlePositionLabel, type TabSources,
} from './tabSummary'

// Сводки на кнопках вкладок окна клипа. Кнопки, подписка на хранилища и
// открытая вкладка — ConnectedClipTabs.test.tsx и test_clip_tabs_browser.cjs.

const say = (key: string, fallback: string) => (key ? `[${key}]` : '') || fallback
const plain = (_key: string, fallback: string) => fallback

const none: TabSources = {
  title: { values: null, off: false }, subs: undefined, color: undefined,
  music: undefined, footage: undefined, frame: undefined,
}

it('the music tab exists only with the chart; frame has no clear button', () => {
  expect(clipTabDefs(true).map(([id]) => id)).toEqual(['title', 'subs', 'color', 'frame', 'music', 'footage'])
  expect(clipTabDefs(false).map(([id]) => id)).toEqual(['title', 'subs', 'color', 'frame', 'footage'])
  expect(Object.keys(TAB_CLEAR)).toEqual(['title', 'subs', 'color', 'music', 'footage'])
})

it('the title shows position and size in its own colours; removed or unknown — a clean button', () => {
  const values = { position: 'top', size: 1.25, colour: '#ff0000', outline: 4, plate: true,
    plate_colour: '#000000', plate_alpha: 0.5 }
  expect(tabSummaryOf('title', { ...none, title: { values, off: false } }, plain)).toEqual({
    value: 'Сверху · ×1.25',
    style: 'color:#ff0000;-webkit-text-stroke:1px #000;background:rgba(0, 0, 0, 0.5);',
    on: true,
  })
  expect(tabSummaryOf('title', { ...none, title: { values: { ...values, outline: 0, plate: false }, off: false } }, plain).style)
    .toBe('color:#ff0000;')
  expect(tabSummaryOf('title', { ...none, title: { values, off: true } }, plain)).toEqual({ value: '', style: '' })
  expect(tabSummaryOf('title', none, plain)).toEqual({ value: '', style: '' })
})

it('subtitles show style and position in the style font; off — clean', () => {
  const subs = { enabled: true, style: 'marker_box', position: 'middle' } as never
  expect(tabSummaryOf('subs', { ...none, subs }, say)).toEqual({
    value: '[opt_sub4_n] · [js_subs_pos_middle]', style: 'font-family:"Peakclip Sub Marker"', on: true,
  })
  expect(tabSummaryOf('subs', { ...none, subs: { enabled: true, style: 'odd', position: 'odd' } as never }, plain))
    .toEqual({ value: 'odd · Авто', style: 'font-family:inherit', on: true })
  expect(tabSummaryOf('subs', { ...none, subs: { ...(subs as object), enabled: false } as never }, plain).value).toBe('')
  expect(tabSummaryOf('subs', none, plain).value).toBe('')
})

it('colour names the moved knobs; music and footage name the pick', () => {
  const color = { brightness: 0.2, contrast: 1, saturation: 1, gamma: 1 }
  expect(tabSummaryOf('color', { ...none, color }, plain)).toMatchObject({ value: 'Яркость', on: true })
  expect(tabSummaryOf('color', none, plain)).toEqual({ value: '', style: '' })
  expect(tabSummaryOf('music', { ...none, music: { artist: 'A', title: 'B' } as never }, plain))
    .toEqual({ value: 'A — B', style: '', on: true })
  expect(tabSummaryOf('music', none, plain)).toEqual({ value: '', style: '', on: false })
  expect(tabSummaryOf('footage', { ...none, footage: { title: 'Лес', position: 'top', share: 0.4 } as never }, plain))
    .toEqual({ value: 'Лес · сверху 40%', style: '', on: true })
  expect(tabSummaryOf('footage', none, plain)).toEqual({ value: '', style: '', on: false })
  // Положение вставки — словом выбранного языка (до 6.6г-г2 — только срез 2).
  expect(tabSummaryOf('footage', { ...none, footage: { title: 'Лес', position: 'top', share: 0.4 } as never }, say).value)
    .toBe('Лес · [js_foot_top] 40%')
})

it('frame names the mode, then the template that ran, then auto', () => {
  expect(tabSummaryOf('frame', { ...none, frame: 'blur' }, plain)).toEqual({ value: 'Полный кадр с размытием', style: '' })
  expect(tabSummaryOf('frame', { ...none, frame: 'webcam_screen' }, say).value).toBe('[js_tpl_webcam_screen]')
  expect(tabSummaryOf('frame', { ...none, frame: 'mystery' }, plain).value).toBe('Автоматически')
  expect(tabSummaryOf('frame', none, plain).value).toBe('Автоматически')
})

it('labels and colours', () => {
  expect([titlePositionLabel(plain, 'bottom'), titlePositionLabel(plain, 'x')]).toEqual(['Снизу', 'Центр'])
  expect(subStyleLabel(plain, 'neon_drop')).toBe('neon_drop')
  expect(subPositionLabel(plain, 'top')).toBe('Вверху')
  expect(rgbaOf('#102030', 2)).toBe('rgba(16, 32, 48, 1)')
  expect(rgbaOf('102030', 'x')).toBe('rgba(16, 32, 48, 0)')
  expect(rgbaOf('red', 1)).toBe('transparent')
})
