import { expect, it, vi } from 'vitest'
import { createBatchBurnStore } from './batchBurnStore'
import { createExportActions, type ExportPageEffects } from './exportActions'
import { exportUiStore } from './exportUiStore'
import { downloadUrl } from '../../clipRating.js'
import { forceDownload } from '../../download.js'

vi.mock('../../clipRating.js', () => ({ downloadUrl: vi.fn() }))
vi.mock('../../download.js', () => ({ forceDownload: vi.fn() }))

// Пакетное вшивание: что видит кнопка в шапке (batchBurnStore) и строка статуса
// карточки, с которой пакет начали. Остальное exportActions — браузерные
// сценарии test_export_browser.cjs и test_title_burn_browser.cjs.

function card(key: string) {
  const el = document.createElement('article')
  el.dataset.clipKey = key
  el.innerHTML = '<p class="clip__title-status"></p>'
  return el
}

function setup(cards: HTMLElement[], outcome: (card: HTMLElement) => boolean | Error) {
  let job = 'job-1'
  const texts: (string | null)[] = []
  const batch = createBatchBurnStore({ later: () => 0, cancel: () => {} })
  batch.subscribe(() => texts.push(batch.getSnapshot().text))
  const effects = {
    t: (_tr: Record<string, string>, _key: string, fallback: string) => fallback,
    unbakedCards: () => cards,
    currentJob: () => job,
    burnSingleCard: vi.fn(async (one: HTMLElement) => {
      const result = outcome(one)
      if (result instanceof Error) throw result
      return { ok: result }
    }),
  } as unknown as ExportPageEffects
  const actions = createExportActions(effects, batch)
  return { actions, batch, texts, effects, setJob: (next: string) => { job = next } }
}

it('nothing to burn is said on the button and on the card', async () => {
  const from = card('a')
  const { actions, batch } = setup([], () => true)
  await actions.burnAllCards({}, from)
  expect(batch.getSnapshot()).toMatchObject({ running: false, text: 'Во всех клипах всё вшито', success: false })
  expect(from.querySelector('.clip__title-status')!.textContent).toBe('Во всех клипах всё вшито')
})

it('the button counts the clips and ends with the result; a broken card does not keep it busy', async () => {
  const cards = [card('a'), card('b'), card('c')]
  const { actions, batch, texts } = setup(cards, one =>
    one.dataset.clipKey === 'b' ? false : one.dataset.clipKey === 'c' ? new Error('boom') : true)
  vi.spyOn(console, 'error').mockImplementation(() => {})
  const running = actions.burnAllCards({}, null)
  expect(actions.isBatchBurning).toBe(true)
  expect(batch.getSnapshot()).toMatchObject({ running: true })
  await running
  expect(texts).toEqual(['Вшиваю (0/3)…', 'Вшиваю (1/3)…', 'Вшиваю (2/3)…', 'Вшиваю (3/3)…',
    'Вшито 1 из 3 (2 с ошибкой)'])
  expect(batch.getSnapshot()).toMatchObject({ running: false, success: false })
  expect(actions.isBatchBurning).toBe(false)
})

it('all burned is a green result', async () => {
  const { actions, batch } = setup([card('a')], () => true)
  await actions.burnAllCards({}, null)
  expect(batch.getSnapshot()).toMatchObject({ text: '✓ Вшито во все клипы (1)', success: true })
})

it('a new run in the middle stops the batch and frees the button', async () => {
  const cards = [card('a'), card('b')]
  let ctx: ReturnType<typeof setup>
  ctx = setup(cards, () => { ctx.setJob('job-2'); return true })
  await ctx.actions.burnAllCards({}, null)
  expect(ctx.effects.burnSingleCard).toHaveBeenCalledTimes(1)
  expect(ctx.batch.getSnapshot()).toEqual({ armed: false, running: false, text: null, success: false })
})

it('a late old page cannot publish a false batch result over the new page', async () => {
  const batch = createBatchBurnStore({ later: () => 0, cancel: () => {} })
  let answerOld!: (result: { ok: boolean }) => void
  let answerNew!: (result: { ok: boolean }) => void
  const effects = (which: 'old' | 'new'): ExportPageEffects => ({
    t: (_tr: Record<string, string>, _key: string, fallback: string) => fallback,
    unbakedCards: () => [card(which)],
    currentJob: () => 'same-job',
    burnSingleCard: () => new Promise(resolve => {
      if (which === 'old') answerOld = resolve
      else answerNew = resolve
    }),
  }) as unknown as ExportPageEffects
  const oldPage = createExportActions(effects('old'), batch)
  const newPage = createExportActions(effects('new'), batch)
  try {
    const oldRun = oldPage.burnAllCards({}, null)
    const newRun = newPage.burnAllCards({}, null)
    oldPage.dispose()
    expect(batch.getSnapshot().running).toBe(true)
    expect(exportUiStore.batchBusy).toBe(true)
    answerOld({ ok: false })
    await oldRun
    expect(batch.getSnapshot().running).toBe(true)
    expect(exportUiStore.batchBusy).toBe(true)
    answerNew({ ok: true })
    await newRun
    expect(batch.getSnapshot()).toMatchObject({ running: false, success: true, text: '✓ Вшито во все клипы (1)' })
  } finally {
    exportUiStore.clearAll()
    batch.reset()
  }
})

it('a failed download check after leaving does not alert on the next page', async () => {
  vi.stubGlobal('localStorage', { getItem: () => 'ru' })
  let finish!: (value: string | null) => void
  vi.mocked(downloadUrl).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  vi.mocked(forceDownload).mockResolvedValue(false)
  const alert = vi.spyOn(window, 'alert').mockImplementation(() => {})
  const link = document.createElement('a')
  link.className = 'clip__download'
  link.href = '/files/clip.mp4'
  link.download = 'clip.mp4'
  const player = document.createElement('video')
  player.className = 'clip__player'
  player.dataset.fileId = 'file-1'
  const card = document.createElement('article')
  card.className = 'clip'
  card.append(player, link)
  document.body.append(card)
  const { actions } = setup([], () => true)
  actions.startDownload(link)
  actions.dispose()
  finish(null)
  await new Promise(resolve => setTimeout(resolve, 0))
  expect(alert).not.toHaveBeenCalled()
  card.remove()
  alert.mockRestore()
  vi.unstubAllGlobals()
})
