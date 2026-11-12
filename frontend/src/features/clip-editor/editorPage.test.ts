import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createEditorProvider } from './editorProvider'
import { startEditorPage } from './editorPage'
import { batchBurnStore, type BatchBurnPort } from './batchBurnStore'
import { peakChartStore, type PeakClipPort } from '../clips/peakChartStore'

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
