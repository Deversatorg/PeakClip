// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { createFootageFileActions } from './footageFileActions'

// Отказы подготовки и удаления своего ролика (P e736932, 5e1a19d): код
// отказа объясняется, прочее — общим текстом вкладки. С 6.5б-2 подготовка и
// удаление — footageFileActions; раньше сценарий вырезал их из legacy.js (файл назывался legacy.footageErrors.test.ts).

function setup(reply: unknown, removal: unknown) {
  const statuses: [string, string | undefined][] = []
  const card = { dataset: { clipKey: 'clip-a' }, isConnected: true } as unknown as HTMLElement
  const actions = createFootageFileActions({
    store: { setPick: vi.fn(), updatePick: vi.fn(), setBurned: vi.fn() } as never,
    state: () => ({ pick: { id: 'item-1', ready: false }, burned: null, status: null }) as never,
    loadCatalog: async () => ({}),
    save: vi.fn(), commit: vi.fn(), sync: vi.fn(), preview: vi.fn(), colorPreview: vi.fn(),
    setStatus: (_card, text, kind) => statuses.push([text, kind]),
    setAddStatus: (_card, text, kind) => statuses.push([text, kind]),
    fillGrid: async () => undefined,
    cards: () => [],
    prepareItem: async () => reply as never,
    deleteItem: async () => removal as never,
    fileLinks: () => null, validUrl: () => false, activeVersion: () => null,
    language: () => ({}),
    t: (_tr, _key, fallback) => fallback,
  })
  return { actions, card, statuses }
}

it.each([
  ['footage_busy', 'Сейчас готовятся другие ролики'],
  ['pilot_paused', 'временно приостановлены'],
  ['not_found', 'Не удалось подготовить ролик'],
  [undefined, 'Не удалось подготовить ролик'],
])('prepare refusal %s', async (detail, text) => {
  const { actions, card, statuses } = setup({ kind: 'failed', detail }, null)
  await actions.prepare(card)
  expect(statuses.at(-1)?.[0]).toContain(text)
  expect(statuses.at(-1)?.[1]).toBe('error')
})

it.each([
  ['footage_render_busy', 'используется при обработке клипа'],
  ['Свой текст сервера', 'Не удалось удалить файл'],
  [undefined, 'Не удалось удалить файл'],
])('delete refusal %s', async (detail, text) => {
  const { actions, card, statuses } = setup(null, { ok: false, detail })
  expect(await actions.remove(card, 'item-1')).toBe(false)
  expect(statuses.at(-1)).toEqual([expect.stringContaining(text), 'error'])
})

it('accepted footage work finishes without updating a released editor page', async () => {
  let answerPrepare!: (value: unknown) => void
  let answerDelete!: (value: unknown) => void
  let alive = true
  const card = { dataset: { clipKey: 'clip-a' }, isConnected: true } as unknown as HTMLElement
  const store = { setPick: vi.fn(), updatePick: vi.fn(), setBurned: vi.fn() }
  const loadCatalog = vi.fn(async () => ({}))
  const sync = vi.fn()
  const actions = createFootageFileActions({
    alive: () => alive,
    store: store as never,
    state: () => ({ pick: { id: 'item-1', ready: false }, burned: null, status: null }) as never,
    loadCatalog, save: vi.fn(), commit: vi.fn(), sync, preview: vi.fn(), colorPreview: vi.fn(),
    setStatus: vi.fn(), setAddStatus: vi.fn(), fillGrid: vi.fn(), cards: () => [card],
    prepareItem: () => new Promise(resolve => { answerPrepare = resolve }) as never,
    deleteItem: () => new Promise(resolve => { answerDelete = resolve }) as never,
    fileLinks: () => null, validUrl: () => false, activeVersion: () => null,
    language: () => ({}), t: (_tr, _key, fallback) => fallback,
  })
  const preparing = actions.prepare(card)
  const deleting = actions.remove(card, 'item-1')
  alive = false
  answerPrepare({ kind: 'ready', duration: 10 })
  answerDelete({ ok: true })
  await Promise.all([preparing, deleting])
  expect(store.updatePick).not.toHaveBeenCalled()
  expect(store.setPick).not.toHaveBeenCalled()
  expect(loadCatalog).not.toHaveBeenCalled()
  expect(sync).not.toHaveBeenCalled()
})
