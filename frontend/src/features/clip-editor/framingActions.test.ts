// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest'
import type { FrameRenderOptions } from './frameRender'
import { createFramingActions, type FramingActionDeps } from './framingActions'
import * as framingStore from './framingStore'

// Кадр 9:16 карточки: что уходит в перерендер и как новая версия кадра
// ложится на карточку. Очередь, двойника и устаревший ответ проверяет
// frameRender.test.ts; на странице — test_frame_render_browser.cjs и
// сценарии кадра в test_clip_editor_browser.cjs.

afterEach(() => { framingStore.clear() })

type Links = { wideUrl?: string | null, verticalUrl?: string | null, subtitleUrl?: string | null }

function setup(links: Links = { wideUrl: '/files/j/%D0%BA%D0%BB%D0%B8%D0%BF.mp4',
  verticalUrl: '/files/j/v%201.mp4', subtitleUrl: '/files/j/s.ass' }) {
  const card = { dataset: { clipKey: 'k1' } } as unknown as HTMLElement
  const twin = { dataset: { clipKey: 'k2' } } as unknown as HTMLElement
  let shown: Links | null = links
  const calls: unknown[][] = []
  const renders: FrameRenderOptions[] = []
  const deps: FramingActionDeps = {
    job: () => 'job-a',
    store: framingStore,
    links: () => shown,
    recover: vi.fn(() => null),
    validUrl: url => typeof url === 'string' && url.startsWith('/files/'),
    colorGrade: key => ({ key, brightness: 0.2 }),
    waitForRender: vi.fn(),
    cardForKey: () => card,
    twins: () => [twin],
    title: target => target === card ? '  Название  ' : 'Двойник',
    applyBurn: (...args) => { calls.push(['burn', ...args]) },
    sessionExpired: vi.fn(),
    t: (tr, key, fallback) => tr[key] ?? fallback,
    render: async options => { renders.push(options) },
  }
  return { card, twin, deps, calls, renders, actions: createFramingActions(deps),
    setLinks: (next: Links | null) => { shown = next } }
}

it('sends the clean master, the card files, the panel mode and the colour grade', async () => {
  const { card, deps, renders, actions } = setup()
  framingStore.ensure('k1')
  await actions.rerender(card, {})
  expect(renders).toHaveLength(1)
  expect(renders[0]).toMatchObject({ card, jobId: 'job-a', generation: framingStore.getGeneration(),
    waitForRender: deps.waitForRender, currentJob: deps.job, cardForKey: deps.cardForKey, twinCards: deps.twins,
    askToSignIn: deps.sessionExpired, currentGeneration: framingStore.getGeneration })
  expect(renders[0]?.payload).toEqual({ clip_url: '/files/j/клип.mp4', vertical_url: '/files/j/v 1.mp4',
    subtitle_url: '/files/j/s.ass', mode: 'auto', manual_crop: null, color_grade: { key: 'k1', brightness: 0.2 } })

  framingStore.setMode('k1', 'manual')
  framingStore.setCrop('k1', { x: 0.1, y: 0, width: 0.4, height: 1 })
  await actions.rerender(card, {})
  expect(renders[1]?.payload).toMatchObject({ mode: 'manual', manual_crop: { x: 0.1, y: 0, width: 0.4, height: 1 } })
  framingStore.setMode('k1', 'blur')
  await actions.rerender(card, {})
  expect(renders[2]?.payload).toMatchObject({ mode: 'blur', manual_crop: null })
})

it('files the card does not have go as null; a card without state starts in auto', async () => {
  const { card, renders, actions } = setup({ wideUrl: '/files/j/a.mp4', verticalUrl: 'blob:x', subtitleUrl: null })
  await actions.rerender(card, {})
  expect(renders[0]?.payload).toMatchObject({ vertical_url: null, subtitle_url: null, mode: 'auto' })
  expect(framingStore.has('k1')).toBe(true)
})

it('a damaged master is recovered and the links are read again; lost for good — the panel says so', async () => {
  const { card, deps, renders, actions, setLinks } = setup({ wideUrl: 'undefined', verticalUrl: '/files/j/old.mp4' })
  vi.mocked(deps.recover).mockImplementation(() => {
    setLinks({ wideUrl: '/files/j/a.mp4', verticalUrl: '/files/j/new.mp4' })
    return '/files/j/a.mp4'
  })
  await actions.rerender(card, {})
  expect(renders[0]?.payload).toMatchObject({ clip_url: '/files/j/a.mp4', vertical_url: '/files/j/new.mp4' })

  const lost = setup({ wideUrl: 'undefined' })
  await lost.actions.rerender(lost.card, { js_clip_url_damaged: 'Ссылка потеряна' })
  expect(lost.renders).toEqual([])
  expect(framingStore.get('k1')).toMatchObject({ status: { kind: 'error', text: 'Ссылка потеряна' }, busy: false })
})

it('the panel speaks the page language and its status goes to the store', async () => {
  const { card, renders, actions } = setup()
  await actions.rerender(card, { js_framing_done: 'Done {version}', js_render_queue_full: 'Full' })
  const [options] = renders as [FrameRenderOptions]
  expect(options.messages).toMatchObject({ done: 'Done {version}', queueFull: 'Full',
    processing: 'Рендер кадрирования в ffmpeg…', error: 'Ошибка' })
  options.setUi({ kind: 'busy', text: 'x' }, true)
  expect(framingStore.get('k1')).toMatchObject({ status: { kind: 'busy', text: 'x' }, busy: true })
  expect(options.currentStatus()).toEqual({ kind: 'busy', text: 'x' })
  options.setUi(null)
  expect(framingStore.get('k1')).toMatchObject({ status: null, busy: false })
  expect(options.hasState()).toBe(true)
  framingStore.clear()
  expect(options.hasState()).toBe(false)
  expect(options.currentStatus()).toBeNull()
})

it('the result lands on each card with the trimmed title of the clicked one', async () => {
  const { card, twin, calls, renders, actions } = setup()
  await actions.rerender(card, { lang: 'ru' })
  const [options] = renders as [FrameRenderOptions]
  options.applyResult(twin, { version_id: 'v2', template: 'blur', mode: 'smart' })
  expect(calls).toEqual([['burn', twin, { version_id: 'v2', template: 'blur', mode: 'smart' }, 'Название', { lang: 'ru' }]])
  expect(framingStore.get('k2'), 'the template names the frame before the mode').toMatchObject({ active_version: 'v2', badge: 'v2 (blur)' })
})

it('a new frame version: the badge, the versions, then the file on the card', () => {
  const { card, deps, calls, actions } = setup()
  const versions = [{ version_id: 'v1' }, { version_id: 'v3' }]
  actions.apply(card, { active_version: 'v3', mode: 'smart', versions }, 'T', {})
  expect(framingStore.get('k1')).toMatchObject({ active_version: 'v3', badge: 'v3 (smart)', versions })
  expect(calls).toEqual([['burn', card, { active_version: 'v3', mode: 'smart', versions }, 'T', {}]])
  expect(deps.recover).not.toHaveBeenCalled()

  actions.apply(card, { version_id: 'v4', active_version: 'v3' }, 'T', {})
  expect(framingStore.get('k1')).toMatchObject({ active_version: 'v4', badge: 'v4 ()', versions })
  actions.apply(card, {}, 'T', {})
  expect(framingStore.get('k1')).toMatchObject({ active_version: 'v4', badge: 'v4 ()' })
})

it('a damaged master is repaired before the file lands; a card without a key is left alone', () => {
  const { card, deps, calls, actions, setLinks } = setup({ wideUrl: 'undefined' })
  vi.mocked(deps.recover).mockImplementation(() => {
    calls.push(['recover'])
    setLinks({ wideUrl: '/files/j/a.mp4' })
    return '/files/j/a.mp4'
  })
  actions.apply(card, { version_id: 'v2' }, 'T', {})
  expect(calls.map(call => call[0])).toEqual(['recover', 'burn'])

  const bare = { dataset: {} } as unknown as HTMLElement
  actions.apply(bare, { version_id: 'v2' }, 'T', {})
  expect(calls).toHaveLength(2)
})

it('a card without a key is not rendered', async () => {
  const { renders, actions } = setup()
  await actions.rerender({ dataset: {} } as unknown as HTMLElement, {})
  expect(renders).toEqual([])
})
