import { expect, it } from 'vitest'
import { createClipCardShellHost } from './clipCardShellHost'
import { reconcileClips } from '../clips/reconcileClips'

it('mounts the shell in a stable article and releases it when the list resets', () => {
  const host = createClipCardShellHost()
  const list = document.createElement('div')
  const card = host.make({ sig: 'signature-1', model: {
    domKey: 'clip-1', className: 'clip clip--v', serverKey: 'server-1',
    candidate: 'candidate-1', runId: 'run-1', rank: 2, sourceName: 'Chat',
    eventSeconds: 25, words: true, mainUrl: '/clip.mp4', mainFmt: '9:16',
    tabs: [], activeTab: null, missingPanelText: '', hasExtras: false,
    rating: null, vote: false, music: {}, footage: {},
  } })
  list.append(card)

  expect(card.dataset.clipSig).toBe('signature-1')
  expect(card.dataset.clipKey).toBe('clip-1')
  expect(card.dataset.rank).toBe('2')
  expect(card.querySelector('.clip__media-mount')).toBeTruthy()
  expect(card.querySelector('.clip__export-mount')?.getAttribute('data-href')).toBe('/clip.mp4')

  host.disposeAll(list)
  expect(card.childElementCount).toBe(0)
  host.dispose(card)
})

it('reuses the mounted React card until its signature changes', () => {
  const host = createClipCardShellHost()
  const list = document.createElement('div')
  const model = {
    domKey: 'clip-1', className: 'clip clip--h', serverKey: '', candidate: '',
    runId: '', rank: 1, sourceName: '', eventSeconds: 0, words: false,
    mainUrl: '/one.mp4', mainFmt: '16:9', tabs: [], activeTab: null,
    missingPanelText: '', hasExtras: false, rating: null, vote: false,
    music: {}, footage: {},
  }
  const options = { make: host.make, dispose: host.dispose }
  const first = reconcileClips(list, [{ key: 'clip-1', sig: 'v1', model }], options)[0]!
  expect(reconcileClips(list, [{ key: 'clip-1', sig: 'v1', model }], options)).toEqual([])
  expect(list.firstElementChild).toBe(first)

  const second = reconcileClips(list, [{ key: 'clip-1', sig: 'v2', model }], options)[0]!
  expect(second).not.toBe(first)
  expect(first.childElementCount).toBe(0)
  expect(second.querySelector('.clip__media-mount')).toBeTruthy()
  host.disposeAll(list)
})
