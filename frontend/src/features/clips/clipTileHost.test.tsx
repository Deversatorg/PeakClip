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
