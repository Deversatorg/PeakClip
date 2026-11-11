import { afterEach, beforeEach, expect, it } from 'vitest'
import { SubtitleSelectionStore } from './subtitleSelectionStore'
import { SubtitleNoteStore } from './subtitleNoteStore'
import { createSubtitleCardActions, type SubtitleCardActions } from './subtitleCardActions'

let log: unknown[][]
let states: SubtitleSelectionStore
let notes: SubtitleNoteStore
let open: HTMLElement | null
let actions: SubtitleCardActions

/** Карточка страницы: поле названия с ключом выбора, прогон и момент. */
function card(key: string, candidate: string, words = true): HTMLElement {
  const node = document.createElement('div')
  node.className = 'clip'
  node.dataset.clipKey = key
  node.dataset.candidate = candidate
  node.dataset.runId = 'run-1'
  if (words) node.dataset.words = '1'
  node.innerHTML = `<input class="clip__title-input" data-clip-id="${key}">`
  document.body.appendChild(node)
  return node
}
const name = (node: HTMLElement) => node.dataset.clipKey

beforeEach(() => {
  log = []
  states = new SubtitleSelectionStore()
  notes = new SubtitleNoteStore()
  open = null
  actions = createSubtitleCardActions({
    states, notes,
    openCard: key => (open && open.dataset.clipKey === key ? open : null),
    twins: node => [...document.querySelectorAll<HTMLElement>('.clip')]
      .filter(other => other !== node && other.dataset.candidate === node.dataset.candidate),
    syncCta: node => log.push(['cta', name(node)]),
    preview: node => log.push(['preview', name(node)]),
  })
})
afterEach(() => { document.body.innerHTML = '' })

it('правка субтитров: своя карточка и пара получают один выбор, обе помечены; превью — своей', () => {
  const chat = card('chat-1', 'm1')
  const ml = card('ml-1', 'm1')
  const other = card('chat-2', 'm2')
  actions.change(chat, { kind: 'style', value: 'neon_drop' })

  expect(states.get('chat-1')?.style).toBe('neon_drop')
  expect(states.get('ml-1')).toEqual(states.get('chat-1'))
  expect(states.get('chat-2')).toBeUndefined()
  expect(log).toEqual([['cta', 'chat-1'], ['cta', 'ml-1'], ['preview', 'chat-1']])
  expect([chat, ml, other].map(node => node.dataset.touched)).toEqual(['1', '1', undefined])
})

it('без поля названия правка и запись ничего не делают', () => {
  const bare = document.createElement('div')
  bare.dataset.clipKey = 'x'
  actions.change(bare, { kind: 'toggle' })
  actions.change(null, { kind: 'toggle' })
  actions.store(bare, { enabled: true, style: 'tiktok_classic', position: 'bottom' } as never)
  expect(log).toEqual([])
  expect(states.get('x')).toBeUndefined()
})

it('в прожиг — выбор карточки со словами, без выбора — умолчания; клипу без слов — ничего', () => {
  const chat = card('chat-1', 'm1')
  const plain = card('chat-2', 'm2', false)
  const defaults = actions.forBurn(chat)
  expect(defaults).toEqual({ enabled: expect.any(Boolean), style: expect.any(String), position: expect.any(String) })
  actions.change(chat, { kind: 'style', value: 'neon_drop' })
  expect(actions.forBurn(chat)?.style).toBe('neon_drop')
  expect(actions.forBurn(plain)).toBeUndefined()
  expect(actions.forBurn(null)).toBeUndefined()
})

it('подпись под субтитрами пишет только открытая в окне карточка', () => {
  const chat = card('chat-1', 'm1')
  actions.note(chat, 'Файл без субтитров')
  expect(notes.getSnapshot('chat-1')).toBe('')
  open = chat
  actions.note(chat, 'Файл без субтитров')
  expect(notes.getSnapshot('chat-1')).toBe('Файл без субтитров')
})
