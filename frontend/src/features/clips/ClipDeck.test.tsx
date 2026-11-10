import { act, render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ClipDeck from './ClipDeck'
import { createDeckStore, tileLabel, type DeckItem, type TileModel } from './deckStore'

afterEach(() => vi.useRealTimers())

function model(key: string, server: string, rank: number, title: string): TileModel {
  const rankLabel = `Место ${rank}`
  return { domKey: key, serverKey: server, hero: rank === 1, vertical: false, mainUrl: `/files/${key}.mp4#t=0.1`,
    fileId: '', rank, title, eventTime: '0:05', duration: '30', secondsLabel: 'с', sourceName: '', marks: [],
    openLabel: tileLabel('Открыть: {rank}', rankLabel, title), replaceLabel: tileLabel('Заменить: {rank}', rankLabel, title),
    deleteLabel: tileLabel('Удалить: {rank}', rankLabel, title), replaceTitle: 'Заменить клип', deleteTitle: 'Удалить клип',
    labels: { rank: rankLabel, open: 'Открыть: {rank}', replace: 'Заменить: {rank}', delete: 'Удалить: {rank}' } }
}
const tile = (key: string, server: string, rank: number, title: string): DeckItem =>
  ({ kind: 'tile', key, sig: `${key}|${rank}`, model: model(key, server, rank, title) })

it('renders groups, tiles, placeholders and the empty line with the old attributes', () => {
  const store = createDeckStore()
  const view = render(<ClipDeck store={store} />)
  act(() => {
    store.setItems([{ kind: 'group', group: { title: 'Топ-2 чата', note: 'n' } }, tile('a', 'uid-a', 1, 'A'),
      { kind: 'pending', key: 'op-1', sig: 'op|queued', pending: { domKey: 'op-1', working: true, vertical: false, label: 'Режу…' } }], 'h')
    store.setManage(true, true)
  })
  const deck = view.container.querySelector('#clipDeck')!
  expect([...deck.classList].sort()).toEqual(['clipdeck', 'clipdeck--h', 'clipdeck--manage', 'clipdeck--replace'])
  expect(deck.querySelector('.clips__group h3')).toHaveTextContent('Топ-2 чата')
  const a = deck.querySelector<HTMLElement>('.cliptile[data-server-key="uid-a"]')!
  expect(a.dataset).toMatchObject({ clipKey: 'a', rank: '1', clipSig: 'a|1' })
  expect(a).toHaveClass('cliptile--top')
  expect(deck.querySelector('.cliptile--pending.is-working')).toHaveAttribute('aria-busy', 'true')
  act(() => store.setItems([], null))
  act(() => store.setItems([{ kind: 'empty', text: 'Все клипы удалены' }], 'h'))
  expect(deck.querySelector('.clipdeck__empty')).toHaveTextContent('Все клипы удалены')
})

it('edits live over the server model: name and labels, burned and replacing marks, open tile', () => {
  const store = createDeckStore()
  const view = render(<ClipDeck store={store} />)
  act(() => store.setItems([tile('a', 'uid-a', 1, 'A'), tile('b', 'uid-b', 2, 'B')], 'h'))
  act(() => { store.setTitle('b', 'Новое'); store.setBurned('b', 'заголовок вшит'); store.setOpen('b') })
  const b = () => view.container.querySelector<HTMLElement>('.cliptile[data-server-key="uid-b"]')!
  expect(b().querySelector('.cliptile__name')).toHaveTextContent('Новое')
  expect(b().querySelector('.cliptile__open')).toHaveAttribute('aria-label', 'Открыть: Место 2. Новое')
  expect(b()).toHaveClass('is-open')
  // A new server model keeps the edits.
  act(() => store.setItems([tile('b', 'uid-b', 1, 'B')], 'h'))
  expect(b().querySelector('.cliptile__name')).toHaveTextContent('Новое')
  expect(b().querySelector('.cliptile__mark--burned')).toHaveTextContent('заголовок вшит')
  act(() => store.setReplacing(new Set(['uid-b']), 'Заменяю…'))
  expect(b()).toHaveClass('cliptile--replacing')
  expect([...b().querySelectorAll<HTMLButtonElement>('.cliptile__act')].every(button => button.disabled)).toBe(true)
  expect(b().querySelector('.cliptile__mark--busy')).toHaveTextContent('Заменяю…')
  act(() => store.unsetBurned('b'))
  expect(b().querySelector('.cliptile__mark--burned')).toBeNull()
})

it('focus goes to the asked tile, the flash fades, the neighbour is the next or the previous tile', () => {
  vi.useFakeTimers()
  const store = createDeckStore()
  const view = render(<ClipDeck store={store} />)
  act(() => store.setItems([tile('a', 'uid-a', 1, 'A'), tile('b', 'uid-b', 2, 'B'), tile('c', 'uid-c', 3, 'C')], 'h'))
  expect(store.neighbour('uid-b')).toBe('uid-c')
  expect(store.neighbour('uid-c')).toBe('uid-b')
  expect(store.neighbour('uid-x')).toBe('')
  act(() => store.focus('uid-c'))
  expect(document.activeElement).toBe(view.container.querySelector('.cliptile[data-server-key="uid-c"] .cliptile__open'))
  act(() => store.flash('a'))
  expect(view.container.querySelector('.cliptile[data-server-key="uid-a"]')).toHaveClass('is-flashed')
  act(() => { vi.advanceTimersByTime(1200) })
  expect(view.container.querySelector('.cliptile[data-server-key="uid-a"]')).not.toHaveClass('is-flashed')
  act(() => store.clear())
  expect(view.container.querySelectorAll('.cliptile')).toHaveLength(0)
})

it('a tile click opens the clip; its action buttons delete or replace without opening', () => {
  const store = createDeckStore()
  const commands = { open: vi.fn() }
  const manage = { remove: vi.fn(), replace: vi.fn() }
  const view = render(<ClipDeck store={store} commands={commands} manage={manage} />)
  act(() => {
    store.setItems([tile('k-a', 'uid-a', 1, 'A'),
      { kind: 'pending', key: 'op-1', sig: 'op|queued', pending: { domKey: 'op-1', working: false, vertical: false, label: 'Ждёт' } }], 'h')
    store.setManage(true, true)
  })
  const deck = view.container.querySelector('#clipDeck')!
  const a = deck.querySelector<HTMLElement>('.cliptile[data-server-key="uid-a"]')!
  a.querySelector<HTMLElement>('.cliptile__open')!.click()
  a.querySelector<HTMLElement>('.cliptile__rank')!.click()
  a.querySelector<HTMLElement>('.cliptile__act--delete')!.click()
  a.querySelector<HTMLElement>('.cliptile__act--replace svg')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  deck.querySelector<HTMLElement>('.cliptile--pending')!.click()
  expect(commands.open.mock.calls).toEqual([['k-a'], ['k-a'], ['op-1']])
  expect(manage.remove.mock.calls).toEqual([['uid-a', true]])
  expect(manage.replace.mock.calls).toEqual([['uid-a']])
})

it('a tile being replaced keeps its buttons inert', () => {
  const store = createDeckStore()
  const manage = { remove: vi.fn(), replace: vi.fn() }
  const view = render(<ClipDeck store={store} manage={manage} />)
  act(() => {
    store.setItems([tile('k-a', 'uid-a', 1, 'A')], 'h')
    store.setReplacing(new Set(['uid-a']), 'Заменяю…')
  })
  const a = view.container.querySelector<HTMLElement>('.cliptile[data-server-key="uid-a"]')!
  a.querySelector<HTMLElement>('.cliptile__act--delete')!.click()
  a.querySelector<HTMLElement>('.cliptile__act--replace')!.click()
  expect(manage.remove).not.toHaveBeenCalled()
  expect(manage.replace).not.toHaveBeenCalled()
})
