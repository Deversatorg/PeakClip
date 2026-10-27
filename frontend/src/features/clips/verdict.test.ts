import { expect, it } from 'vitest'
import { verdictFacts, type VerdictTexts } from './verdict'

const x: VerdictTexts = {
  say: (key, fallback) => `${key}|${fallback}`,
  isNativeVertical: (clip) => clip.vertical_mode === 'native',
  cropKey: (mode) => (mode === 'crop' ? 'opt_crop_n' : ''),
  styleKey: (style) => (style === 'tiktok_classic' ? 'sub_classic' : ''),
  trackName: (track) => (track === 'staged_v3' ? 'graded v3' : track),
}
const row = (f: ReturnType<typeof verdictFacts>[number]) => [f.label, f.value, f.warn, f.extra]

it('нет клипов — нет фактов', () => {
  expect(verdictFacts([], true, x)).toEqual([])
})

it('вертикаль с кадрированием, субтитры, язык и модель в DEV', () => {
  const facts = verdictFacts([
    { vertical_url: '/v.mp4', vertical_mode: 'crop', subtitle_lines: 0, language: 'ru', model_track: 'staged_v3' },
    { vertical_url: '/v2.mp4', subtitle_lines: 3, subtitle_style: 'tiktok_classic', model_seen_vod: true },
  ], false, x)
  expect(facts.map(row)).toEqual([
    ['js_verdict_fmt|Формат', '9:16', false, ''],
    ['js_verdict_crop|Кадрирование', 'opt_crop_n|crop', false, ''],
    ['js_dl_subs|Субтитры', 'sub_classic|tiktok_classic', false, ''],
    ['js_verdict_lang|Язык', 'RU', false, ''],
    ['js_verdict_model|Модель', 'js_model_track_staged_v3|graded v3', false, 'dev-only'],
    ['', 'js_model_seen_vod|училась на этой записи', true, 'dev-only'],
  ])
})

it('9:16 заказан и не вышел; без субтитров; снятое вертикально не кадрировалось', () => {
  expect(verdictFacts([{ subtitle_lines: 0 }], true, x).map(row)).toEqual([
    ['js_verdict_fmt|Формат', '16:9', false, ''],
    ['', 'js_vert_failed|9:16 не вышло', true, ''],
    ['js_no_subs|Без субтитров', '', false, ''],
  ])
  const native = verdictFacts([{ vertical_mode: 'native' }], true, x).map(row)
  expect(native[0]).toEqual(['js_verdict_fmt|Формат', '9:16', false, ''])
  expect(native.some(([label]) => String(label).startsWith('js_verdict_crop'))).toBe(false)
})
