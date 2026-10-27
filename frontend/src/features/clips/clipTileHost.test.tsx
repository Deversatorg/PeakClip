import { expect, it } from 'vitest'
import { createClipTileHost } from './clipTileHost'
import { makeHtmlEntry, reconcileClips } from './reconcileClips'

it('keeps React tiles stable beside unkeyed group headings and releases replaced roots', () => {
  const host = createClipTileHost()
  const deck = document.createElement('div')
  const model = {
    domKey: 'clip-1', serverKey: 'server-1', hero: true, vertical: false,
    mainUrl: '/clip.mp4#t=0.1', fileId: 'clip.mp4', rank: 1,
    title: 'First clip', eventTime: '0:12', duration: '8', secondsLabel: 'с',
    sourceName: 'Chat', marks: [], openLabel: 'Open clip',
    replaceLabel: 'Replace clip', deleteLabel: 'Delete clip',
    replaceTitle: 'Replace', deleteTitle: 'Delete',
  }
  const options = {
    make: (entry: { html?: string; model?: typeof model; sig?: string }) =>
      entry.model ? host.make(entry) : makeHtmlEntry(entry),
    dispose: host.dispose,
  }
  const entries = (sig: string) => [
    { html: '<div class="clips__group"><h3>Chat</h3></div>' },
    { key: 'clip-1', sig, model },
  ]

  const first = reconcileClips(deck, entries('v1'), options)[0]!
  expect(deck.querySelector('.clips__group h3')?.textContent).toBe('Chat')
  expect(first.querySelector('.cliptile__still')).toBeTruthy()
  expect(first.dataset.clipSig).toBe('v1')
  reconcileClips(deck, entries('v1'), options)
  expect(deck.querySelector('.cliptile')).toBe(first)

  const second = reconcileClips(deck, entries('v2'), options)[0]!
  expect(second).not.toBe(first)
  expect(first.childElementCount).toBe(0)
  host.disposeAll(deck)
})

it('draws an add placeholder from data and replaces it when the operation starts', () => {
  const host = createClipTileHost()
  const deck = document.createElement('div')
  const options = { make: host.make, dispose: host.dispose }
  const entry = (state: 'pending' | 'working') => ({
    key: 'op-<a>', sig: 'op|' + state,
    pending: { domKey: 'op-<a>', working: state === 'working', vertical: true, label: 'Режу <клип>' },
  })

  const queued = reconcileClips(deck, [entry('pending')], options)[0]!
  expect(queued.className).toBe('cliptile cliptile--pending')
  expect(queued.dataset.clipKey).toBe('op-<a>')
  expect(queued.getAttribute('aria-busy')).toBe('true')
  expect(queued.querySelector('.cliptile__frame--v .cliptile__spinner')).toBeTruthy()
  // The label is text, not markup.
  expect(queued.querySelector('.cliptile__name')?.textContent).toBe('Режу <клип>')
  expect(queued.querySelector('.cliptile__name')?.childElementCount).toBe(0)

  const working = reconcileClips(deck, [entry('working')], options)[0]!
  expect(working).not.toBe(queued)
  expect(working.classList.contains('is-working')).toBe(true)
  expect(queued.childElementCount).toBe(0)
  host.disposeAll(deck)
})

it('draws group headings and the empty-deck line as text and releases them on redraw', () => {
  const host = createClipTileHost()
  const deck = document.createElement('div')
  const options = { make: host.make, dispose: host.dispose }
  const first = reconcileClips(deck, [{ group: { title: 'Топ-2 <чата>', note: 'Сильные' } }], options)
  expect(first).toEqual([])
  const heading = deck.firstElementChild as HTMLElement
  expect(heading.className).toBe('clips__group')
  expect(heading.querySelector('h3')?.textContent).toBe('Топ-2 <чата>')
  expect(heading.querySelector('p')?.textContent).toBe('Сильные')

  reconcileClips(deck, [{ empty: 'Все клипы удалены' }], options)
  expect(heading.childElementCount).toBe(0)
  expect(deck.innerHTML).toBe('<p class="clipdeck__empty">Все клипы удалены</p>')
  host.disposeAll(deck)
})
