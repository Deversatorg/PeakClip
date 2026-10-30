// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { isWorkRefusalCode, workRefusalMessage } from './shared/workRefusal'
import { sliceLegacy } from './test/legacySlice'

// Отказы подготовки и удаления своего ролика (P e736932, 5e1a19d): код
// отказа объясняется, прочее — общим текстом вкладки.

interface Scope {
  prepareFootage: (card: object) => Promise<void>
  deleteFootage: (card: object, id: string) => Promise<boolean>
}

function setup(reply: unknown, removal: unknown) {
  const statuses: [string, string | undefined][] = []
  const card = { dataset: { clipKey: 'clip-a' }, isConnected: true }
  const scope = sliceLegacy<Scope>(['prepareFootage', 'deleteFootage'], {
    footageState: () => ({ pick: { id: 'item-1', ready: false } }),
    applyFootagePreview: vi.fn(), currentTr: () => ({}),
    t: (_tr: object, _key: string, fallback: string) => fallback,
    setFootageStatus: (_card: object, text: string, kind?: string) => statuses.push([text, kind]),
    setFootageAddStatus: (_card: object, text: string, kind?: string) => statuses.push([text, kind]),
    prepareFootageItem: async () => reply,
    deleteFootageItem: async () => removal,
    isWorkRefusalCode, workRefusalMessage,
  })
  return { scope, card, statuses }
}

it.each([
  ['footage_busy', 'Сейчас готовятся другие ролики'],
  ['pilot_paused', 'временно приостановлены'],
  ['not_found', 'Не удалось подготовить ролик'],
  [undefined, 'Не удалось подготовить ролик'],
])('prepare refusal %s', async (detail, text) => {
  const { scope, card, statuses } = setup({ kind: 'failed', detail }, null)
  await scope.prepareFootage(card)
  expect(statuses.at(-1)?.[0]).toContain(text)
  expect(statuses.at(-1)?.[1]).toBe('error')
})

it.each([
  ['footage_render_busy', 'используется при обработке клипа'],
  ['Свой текст сервера', 'Не удалось удалить ролик'],
  [undefined, 'Не удалось удалить ролик'],
])('delete refusal %s', async (detail, text) => {
  const { scope, card, statuses } = setup(null, { ok: false, detail })
  expect(await scope.deleteFootage(card, 'item-1')).toBe(false)
  expect(statuses.at(-1)).toEqual([expect.stringContaining(text), 'error'])
})
