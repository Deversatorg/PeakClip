// @vitest-environment node
import { expect, it } from 'vitest'
import { createClipRatings } from '../clips/clipRatings'
import { clipCardModel, clipExtrasModel, isNativeVertical, peakInClip, type CardModelContext } from './clipCardModel'

// Модель карточки окна клипа. Разметку по ней рисует ClipCardShell
// (ClipCardShell.test.tsx); вся колода — браузерные сценарии редактора.

const say = (key: string, fallback: string) => (key ? `[${key}]` : '') || fallback
const ratings = createClipRatings({ runId: () => '', save: async () => ({ kind: 'saved' }), touched: () => {} })
const onTabSelect = () => {}
const onTabClear = () => {}
const onRestore = () => {}
const panelActions = { titleChange() {}, titleReturn() {}, titleReset() {}, titlePreset() {}, colorChange() {},
  colorReset() {}, frameRerender() {}, subtitleChange() {} }
const ctx: CardModelContext = { say: (_key, fallback) => fallback, runId: 'page-run', music: true, ratings, onTabSelect,
  onTabClear, onRestore, panelActions, musicPort: {} as CardModelContext['musicPort'],
  footagePort: {} as CardModelContext['footagePort'] }

const clip = {
  uid: 'uid-1', candidate_id: 'c1', url: '/files/j/клип 1.mp4', vertical_url: null, duration_s: 30,
  event_time: '00:05:10', clip_version: { version_id: 'v1', render_window: { start: 300 } },
}

it('a plain clip: wide, hero first, rating asked, subtitles tab only with words', () => {
  const model = clipCardModel(clip, 0, 'k1', ctx)
  expect(model).toMatchObject({
    domKey: 'k1', className: 'clip clip--h clip--hero', serverKey: 'uid-1', candidate: 'c1', runId: 'page-run',
    rank: 1, sourceName: '', eventSeconds: 310, words: false,
    mainUrl: '/files/j/%D0%BA%D0%BB%D0%B8%D0%BF%201.mp4', mainFmt: '16:9',
    restore: { visible: false, label: 'Вернуть исходное видео' },
    panels: { titleSeconds: 30, subsWarning: '' }, hasExtras: true, vote: false,
    music: { duration: 30, peak: 10, peakClock: '0:10' }, footage: { vertical: false },
  })
  expect(model.tabs.map(tab => tab.id)).toEqual(['title', 'color', 'frame', 'music', 'footage'])
  expect(model.tabs[0]).toEqual({ id: 'title', labelKey: 'js_tab_title', label: 'Заголовок' })
  expect(model.onTabSelect).toBe(onTabSelect)
  expect(model.onTabClear).toBe(onTabClear)
  expect(model.onRestore).toBe(onRestore)
  expect(model.panelActions).toBe(panelActions)
  expect(model.musicPort).toBe(ctx.musicPort)
  expect(model.footagePort).toBe(ctx.footagePort)
  expect(model.rating).toMatchObject({ candidate: 'c1', version: 'v1', ratings })
  expect(model.rating!.grades.map(g => g.label)).toEqual(['0 · Мимо', '1 · Слабый', '2 · Хороший', '3 · Очень сильный',
    'Invalid · видео / звук сломаны'])
})

it('vertical, native, ranked from a top, with its own run, words and a warning', () => {
  const vertical = clipCardModel({ ...clip, vertical_url: 'https://s/v.mp4?sig=%2F', run_id: 'own', words: true,
    restorable: 1 }, 2, 'k2', { ...ctx, say }, { source: 'ml', hero: false })
  expect(vertical).toMatchObject({ className: 'clip clip--v', mainUrl: 'https://s/v.mp4?sig=%2F', mainFmt: '9:16',
    runId: 'own', rank: 3, sourceName: '[js_rank_src_ml]', words: true, restore: { visible: true },
    footage: { vertical: true } })
  expect(vertical.tabs.map(tab => tab.id)).toContain('subs')
  const native = clipCardModel({ ...clip, vertical_mode: 'native' }, 1, 'k3', ctx)
  expect(native).toMatchObject({ className: 'clip clip--v', mainFmt: '9:16', mainUrl: '/files/j/%D0%BA%D0%BB%D0%B8%D0%BF%201.mp4' })
  const warned = clipCardModel({ ...clip, subtitle_error: 'нет речи' }, 1, 'k4', { ...ctx, music: false })
  expect(warned.panels.subsWarning).toBe('нет речи')
  expect(warned.tabs.map(tab => tab.id)).toEqual(['title', 'subs', 'color', 'frame', 'footage'])
  expect(clipCardModel({ ...clip, run_id: '' }, 0, 'k5', { ...ctx, runId: '' }).runId).toBe('')
  expect(clipCardModel({ ...clip, run_id: '' }, 0, 'k6', ctx).header.runId).toBe('')
})

it('the service vote replaces the rating; no version — no rating and maybe no extras', () => {
  expect(clipCardModel({ ...clip, rating: null }, 0, 'k', ctx)).toMatchObject({ vote: true, rating: null, hasExtras: false })
  expect(clipCardModel({ ...clip, rating: null, uid: '', clip: '' }, 0, 'k', ctx)).toMatchObject({ vote: false })
  expect(clipCardModel({ ...clip, clip_version: null }, 0, 'k', ctx)).toMatchObject({ rating: null, hasExtras: false })
})

it('extras: details, files and their labels', () => {
  const extras = clipExtrasModel({ boundary_source: 'chat', subtitle_lines: 2, subtitle_style: 'marker_box',
    vertical_mode: 'smart', vertical_confidence: '0.876', vertical_template: 'webcam_screen',
    subtitle_url: '/files/a b.srt', description: 'Текст' }, say, true, false, '/v.mp4', '/w.mp4')
  expect(extras.description).toBe('Текст')
  expect(extras.rows).toEqual([
    { label: '[js_bounds]', value: 'chat' },
    { label: '[js_dl_subs]', value: '[opt_sub4_n]' },
    { label: '[js_verdict_crop]', value: '[js_rung_smart] · [js_conf] 0.88' },
    { label: '[js_template]', value: '[js_tpl_webcam_screen]' },
  ])
  expect(extras.files).toEqual([{ url: '/w.mp4', label: '16:9', kind: 'wide' },
    { url: '/files/a%20b.srt', label: '[js_dl_subs]', kind: 'subtitle' }])
  const flat = clipExtrasModel({ vertical_mode: 'smart', vertical_template: 'x', subtitle_lines: 0, subtitle_style: 'y' },
    (_key, fallback) => fallback, false, true, '', '/w.mp4')
  expect(flat).toMatchObject({ description: '', rows: [], files: [] })
  expect(clipExtrasModel({ vertical_mode: 'odd' }, (_key, fallback) => fallback, true, true, '/v', '/w'))
    .toMatchObject({ rows: [{ value: 'odd' }], files: [{ url: '/w', label: '9:16', kind: 'wide' }] })
})

it('native vertical and the peak inside the clip', () => {
  expect([isNativeVertical({ vertical_mode: 'native' }), isNativeVertical({})]).toEqual([true, false])
  expect(peakInClip(clip)).toBe(10)
  expect(peakInClip({ ...clip, event_time: '00:04:00' }), 'before the clip').toBeNull()
  expect(peakInClip({ ...clip, event_time: '00:06:00' }), 'after the clip').toBeNull()
  expect(peakInClip({ ...clip, clip_version: null })).toBeNull()
})
