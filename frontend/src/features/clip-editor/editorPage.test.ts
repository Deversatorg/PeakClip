import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createEditorProvider } from './editorProvider'
import { startEditorPage } from './editorPage'
import { batchBurnStore, type BatchBurnPort } from './batchBurnStore'
import { peakChartStore, type PeakClipPort } from '../clips/peakChartStore'
import { healthStore } from '../run/healthStore'
import { loadTitleStyleMeta } from '../../titleStyle.js'
import { titleStyleMetaStore } from './titleStyleMetaStore'
import { createEditorPageContext } from './editorPageContext'
import { wireEditorPage } from './editorPageWiring'
import { clipToasts } from '../clips/toastHost'

vi.mock('../../titleStyle.js', async importOriginal => ({
  ...(await importOriginal<typeof import('../../titleStyle.js')>()),
  loadTitleStyleMeta: vi.fn(() => Promise.resolve(null)),
}))

/* Старт и снятие страницы редактора (6.6г-а). Канал результатов отдаёт
   накопленные ответы сразу при привязке — в конце сборки страницы. Поэтому
   прогон, пришедший до старта, раскладывается уже во время старта: если
   какая-то часть сборки зовёт другую раньше, чем та создана (TDZ), тест
   падает здесь, а не в браузере. */

beforeEach(() => {
  document.body.innerHTML = `<section id="clips-section"><div id="clipsList"></div></section>
    <div id="clipsVerdict"></div><dialog id="clipStage"></dialog>`
  vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 404 })))
  // Node 25 даёт свой localStorage без файла хранения — он не работает.
  const saved = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => saved.get(key) ?? null,
    setItem: (key: string, value: string) => { saved.set(key, String(value)) },
    removeItem: (key: string) => { saved.delete(key) },
    clear: () => saved.clear(),
    key: (i: number) => [...saved.keys()][i] ?? null,
    get length() { return saved.size },
  })
  vi.stubGlobal('matchMedia', window.matchMedia ?? (() => ({ matches: false, addEventListener() {}, removeEventListener() {} })))
})
afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

const clip = (n: number) => ({
  uid: `u${n}`, clip: `clip_${n}.mp4`, candidate_id: `m${n}`, title: `Клип ${n}`,
  url: `/media/clip_${n}.mp4`, rank: n,
})

it('прогон, пришедший до старта, раскладывается во время старта; снятие отпускает страницу', () => {
  const provider = createEditorProvider()
  provider.results.reset({ platform: 'twitch' })
  provider.results.snapshot('job-1', { run_id: 'run-1', status: 'done', clips: [clip(1), clip(2)] })
  provider.results.settle('job-1', { run_id: 'run-1', status: 'done', clips: [clip(1), clip(2)] })

  const runtime = startEditorPage(provider)
  expect(provider.runSnapshot.jobId).toBe('job-1')
  expect(provider.runSnapshot.clips).toHaveLength(2)
  expect(provider.session.getSnapshot().clipKeys).toHaveLength(2)
  expect(typeof runtime.openRunForEditing).toBe('function')

  runtime.dispose?.()
  // Снятая страница больше не принимает результаты: они ждут следующую.
  provider.results.snapshot('job-2', { run_id: 'run-2', status: 'done', clips: [clip(3)] })
  expect(provider.runSnapshot.jobId).toBe('job-1')
})

it('снятая страница отпускает кнопки графика и «Вшить во все»; поздно снятая не трогает следующую', () => {
  const burnPorts = vi.spyOn(batchBurnStore, 'setPort')
  const chartPorts = vi.spyOn(peakChartStore, 'setPort')
  const first = startEditorPage(createEditorProvider())
  const second = startEditorPage(createEditorProvider())
  const burn = burnPorts.mock.calls.at(-1)![0] as BatchBurnPort
  const chart = chartPorts.mock.calls.at(-1)![0] as PeakClipPort
  const burnAll = vi.spyOn(burn, 'burnAll').mockImplementation(() => {})
  const openClip = vi.spyOn(chart, 'openClip').mockImplementation(() => {})
  peakChartStore.setMoments([{ index: 1, at: 300 }])

  // Первая страница снята после старта второй: кнопки отвечают второй.
  first.dispose?.()
  batchBurnStore.arm()
  batchBurnStore.confirm()
  peakChartStore.openClip(0)
  expect(burnAll).toHaveBeenCalledOnce()
  expect(openClip).toHaveBeenCalledOnce()

  // Вторая снята: до следующего старта кнопки не зовут ушедшую страницу.
  second.dispose?.()
  batchBurnStore.arm()
  batchBurnStore.confirm()
  peakChartStore.openClip(0)
  expect(burnAll).toHaveBeenCalledOnce()
  expect(openClip).toHaveBeenCalledOnce()
  batchBurnStore.disarm()
  peakChartStore.reset()
  burnPorts.mockRestore()
  chartPorts.mockRestore()
})

it('поздние метаданные ушедшей страницы не перезаписывают метаданные следующей', async () => {
  let resolveOld!: (value: object | null) => void
  let resolveNew!: (value: object | null) => void
  vi.mocked(loadTitleStyleMeta)
    .mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
    .mockImplementationOnce(() => new Promise(resolve => { resolveNew = resolve }))
  const oldPage = startEditorPage(createEditorProvider())
  const newPage = startEditorPage(createEditorProvider())
  oldPage.dispose?.()
  const fresh = { profiles: { fresh: {} } }
  resolveNew(fresh)
  await Promise.resolve()
  expect(titleStyleMetaStore.getSnapshot()).toBe(fresh)
  resolveOld({ profiles: { old: {} } })
  await Promise.resolve()
  expect(titleStyleMetaStore.getSnapshot()).toBe(fresh)
  newPage.dispose?.()
})

it('сообщения ушедшей страницы снимаются, а сообщения новой остаются', () => {
  const first = createEditorPageContext(createEditorProvider())
  const oldWire = wireEditorPage(first.page)
  first.page.late.actions!.showClipToast('old-page', {})
  const second = createEditorPageContext(createEditorProvider())
  const newWire = wireEditorPage(second.page)
  second.page.late.actions!.showClipToast('new-page', {})
  expect(clipToasts.getSnapshot().map(item => item.text)).toEqual(expect.arrayContaining(['old-page', 'new-page']))
  oldWire.dispose()
  first.release()
  expect(clipToasts.getSnapshot().map(item => item.text)).not.toContain('old-page')
  expect(clipToasts.getSnapshot().map(item => item.text)).toContain('new-page')
  newWire.dispose()
  second.release()
  expect(clipToasts.getSnapshot().map(item => item.text)).not.toContain('new-page')
})

it('ответ оценки после ухода не помечает карточку следующей страницы', async () => {
  let finish!: (reply: Response) => void
  vi.stubGlobal('fetch', vi.fn((url: string) => String(url).includes('/ratings')
    ? new Promise<Response>(resolve => { finish = resolve })
    : Promise.resolve(new Response('{}', { status: 404 }))))
  const first = createEditorPageContext(createEditorProvider())
  const oldWire = wireEditorPage(first.page)
  first.page.actions.runResults.snapshot('job-1', { run_id: 'run-1' })
  const rating = first.page.actions.clipRatings.rate('candidate-1', 'v1', '2')
  oldWire.dispose()
  first.release()
  document.body.insertAdjacentHTML('beforeend',
    '<article class="clip"><div class="clip__rating" data-candidate="candidate-1" data-version="v1"></div></article>')
  const nextCard = document.querySelector<HTMLElement>('article.clip')!
  finish(new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } }))
  await rating
  expect(nextCard.dataset.touched).toBeUndefined()
})

it('поздно снятая страница прекращает свой опрос дорезки, оставляя один опрос новой', async () => {
  document.body.insertAdjacentHTML('beforeend', '<div id="clipDeck"></div>')
  const health = vi.spyOn(healthStore, 'load').mockResolvedValue({ data: { auth: true } } as never)
  const intervals: { fn: () => unknown; ms: number; stopped: boolean }[] = []
  const start = vi.spyOn(globalThis, 'setInterval').mockImplementation((fn, ms) => {
    intervals.push({ fn: fn as () => unknown, ms: Number(ms), stopped: false })
    return intervals.length as unknown as ReturnType<typeof setInterval>
  })
  const stop = vi.spyOn(globalThis, 'clearInterval').mockImplementation(id => {
    const interval = intervals[Number(id) - 1]
    if (interval) interval.stopped = true
  })
  const liveExtensions = () => intervals.filter(({ ms, stopped }) => ms === 2000 && !stopped).length
  const open = async () => {
    const provider = createEditorProvider()
    provider.mount({ startEditorPage })
    await Promise.resolve()
    provider.results.settle('job-1', {
      status: 'done', clips: [clip(1)], extension: {
        id: 'extension-1', status: 'running', ops: [{ id: 'add-1', op: 'add', state: 'working' }],
      },
    })
    return provider
  }
  try {
    const first = await open()
    const second = await open()
    expect(liveExtensions()).toBe(2)
    first.dispose()
    expect(liveExtensions(), 'старая страница больше не опрашивает тот же прогон').toBe(1)
    const before = vi.mocked(globalThis.fetch).mock.calls.length
    const live = intervals.find(({ ms, stopped }) => ms === 2000 && !stopped)
    await live?.fn()
    const jobGets = vi.mocked(globalThis.fetch).mock.calls.slice(before)
      .filter(([url]) => String(url).startsWith('/api/jobs/job-1'))
    expect(jobGets, 'один такт новой страницы даёт один GET дорезки').toHaveLength(1)
    second.dispose()
    expect(liveExtensions(), 'после ухода со страницы нет опроса дорезки').toBe(0)
  } finally {
    health.mockRestore()
    start.mockRestore()
    stop.mockRestore()
  }
})

it('история открывает прогон одним GET и запускает один опрос его дорезки', async () => {
  document.body.insertAdjacentHTML('beforeend', '<div id="clipDeck"></div>')
  const health = vi.spyOn(healthStore, 'load').mockResolvedValue({ data: { auth: true } } as never)
  const jobGets: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (String(url).startsWith('/api/jobs/history-1')) {
      jobGets.push(String(url))
      return new Response(JSON.stringify({
        status: 'done', run_id: 'run-1', clips: [clip(1)],
        extension: { id: 'extension-1', status: 'running', ops: [{ id: 'add-1', op: 'add', state: 'working' }] },
      }), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }
    return new Response('{}', { status: 404 })
  }))
  const intervals: { fn: () => unknown; ms: number; stopped: boolean }[] = []
  const start = vi.spyOn(globalThis, 'setInterval').mockImplementation((fn, ms) => {
    intervals.push({ fn: fn as () => unknown, ms: Number(ms), stopped: false })
    return intervals.length as unknown as ReturnType<typeof setInterval>
  })
  const stop = vi.spyOn(globalThis, 'clearInterval').mockImplementation(id => {
    const interval = intervals[Number(id) - 1]
    if (interval) interval.stopped = true
  })
  const provider = createEditorProvider()
  try {
    provider.mount({ startEditorPage })
    await Promise.resolve()
    await provider.open('history-1', null)
    expect(jobGets, 'открытие истории читает снимок один раз').toHaveLength(1)
    expect(intervals.filter(({ ms, stopped }) => ms === 1200 && !stopped), 'история не запускает опрос задания').toHaveLength(0)
    const extension = intervals.filter(({ ms, stopped }) => ms === 2000 && !stopped)
    expect(extension, 'история запускает один цикл дорезки').toHaveLength(1)
    await extension[0]!.fn()
    expect(jobGets, 'один такт дорезки читает прогон один раз').toHaveLength(2)
    provider.dispose()
    expect(intervals.filter(({ ms, stopped }) => ms === 2000 && !stopped)).toHaveLength(0)
  } finally {
    provider.dispose()
    health.mockRestore()
    start.mockRestore()
    stop.mockRestore()
  }
})
