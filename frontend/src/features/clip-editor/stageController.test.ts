// @vitest-environment node
import { beforeEach, expect, it } from 'vitest'
import { EditorSession } from './editorSessionState'
import { createStageController, type StageCard, type StageController, type StageDialog } from './stageController'

let log: unknown[][]
let session: EditorSession
let cards: Record<string, StageCard & { player: object }>
let dialog: StageDialog & { body: { scrollTop: number } }
let stage: StageController

const makeCard = (key: string) => {
  const player = { key }
  return { hidden: false, dataset: { clipKey: key }, player,
    querySelector: (sel: string) => (sel === '.clip__player' ? player : null) as unknown as Element }
}

beforeEach(() => {
  log = []
  session = new EditorSession()
  cards = { a: makeCard('a'), b: makeCard('b'), c: makeCard('c') }
  session.replaceClips(['a', 'b', 'c'])
  const body = { scrollTop: 40 }
  dialog = {
    open: false, body,
    showModal() { this.open = true; log.push(['showModal']) },
    close() { this.open = false; log.push(['dialog.close']); stage.release() },
    setAttribute: (name, value) => log.push(['set', name, value]),
    removeAttribute: name => log.push(['remove', name]),
    querySelector: sel => (sel === '.clips' ? body : null),
  }
  stage = createStageController({
    session,
    dialog: () => dialog,
    card: key => (key && cards[key]) || null,
    cards: () => Object.values(cards),
    label: card => 'Место ' + card.dataset.clipKey,
    deck: { setOpen: key => log.push(['deck.open', key]), flash: key => log.push(['deck.flash', key]) },
    media: { activate: player => log.push(['media.activate', (player as unknown as { key: string } | null)?.key]),
      close: () => log.push(['media.close']) },
    subtitles: { apply: card => log.push(['subs', card.dataset.clipKey]), close: () => log.push(['subs.close']) },
    tabOpened: (card, tab) => log.push(['tab', card.dataset.clipKey, tab]),
    placeToasts: () => log.push(['toasts']),
    syncOpsMarks: () => undefined,
    closeDownloadMenus: () => log.push(['menus']),
  })
})

const visible = () => Object.values(cards).filter(card => !card.hidden).map(card => card.dataset.clipKey)

it('opens one card: session, tab, visibility and name first, then the dialog, media and subtitles', () => {
  session.selectTab('music')
  stage.open('b')
  expect(log).toEqual([
    ['tab', 'b', 'music'],
    ['deck.open', 'b'], ['set', 'aria-label', 'Место b'],
    ['showModal'], ['toasts'], ['media.activate', 'b'], ['subs', 'b'],
  ])
  expect(session.getSnapshot().selectedKey).toBe('b')
  expect(visible()).toEqual(['b'])
  expect(dialog.body.scrollTop).toBe(0)
})

it('a missing card or dialog opens nothing', () => {
  stage.open('missing')
  expect(log).toEqual([])
  expect(session.getSnapshot().selectedKey).toBeNull()
})

it('closing goes through the dialog; release clears media, menus and flashes the closed tile', () => {
  stage.open('a')
  log = []
  stage.close()
  expect(log).toEqual([
    ['dialog.close'], ['media.close'], ['subs.close'], ['menus'], ['toasts'],
    ['deck.open', null], ['remove', 'aria-label'], ['deck.flash', 'a'],
  ])
  expect(session.getSnapshot().selectedKey).toBeNull()
  expect(visible()).toEqual([])
})

it('leaving the page releases its video without changing the next page deck', () => {
  stage.open('a')
  log = []
  stage.dispose()
  expect(log).toEqual([['media.close']])
})

it('steps around the order and stays put with one card or none open', () => {
  stage.step(1)
  expect(session.getSnapshot().selectedKey, 'nothing open').toBeNull()
  stage.open('c')
  stage.step(1)
  expect(session.getSnapshot().selectedKey).toBe('a')
  stage.step(-1)
  expect(session.getSnapshot().selectedKey).toBe('c')
  session.replaceClips(['c'])
  log = []
  stage.step(1)
  expect(log).toEqual([])
})

it('an open dialog whose card vanished from the order closes itself', () => {
  stage.open('b')
  session.replaceClips(['a', 'c'])
  log = []
  stage.sync()
  expect(log[0]).toEqual(['deck.open', null])
  expect(log).toContainEqual(['dialog.close'])
  expect(dialog.open).toBe(false)
})

it('current is the open card only while the dialog is open', () => {
  expect(stage.current()).toBeNull()
  stage.open('b')
  expect(stage.current()).toBe(cards.b)
  stage.close()
  expect(stage.current()).toBeNull()
})

it('deleting the open clip moves on around the order, skipping cards of the same clip', () => {
  cards.a!.dataset.serverKey = 'u1'
  cards.b!.dataset.serverKey = 'u2'
  // Пара карточек одного клипа (два топа): обе уходят вместе.
  cards.c!.dataset.serverKey = 'u2'
  stage.open('b')
  stage.leave('u2')
  expect(session.getSnapshot().selectedKey, 'c — тот же клип, следующий по кругу — a').toBe('a')
  expect(dialog.open).toBe(true)
})

it('deleting the open clip opens the next one forward, not the one before it', () => {
  // До 6.6г-г2 направление держал только срез 14 стенда (ловушка stage-leave-backwards).
  cards.a!.dataset.serverKey = 'u1'
  cards.b!.dataset.serverKey = 'u2'
  cards.c!.dataset.serverKey = 'u3'
  stage.open('b')
  stage.leave('u2')
  expect(session.getSnapshot().selectedKey).toBe('c')
})

it('deleting the last open clip closes the dialog; another or with the dialog closed — nothing', () => {
  for (const card of Object.values(cards)) card.dataset.serverKey = 'u1'
  stage.leave('u1')
  expect(log, 'окно закрыто').toEqual([])
  stage.open('a')
  log = []
  stage.leave('u9')
  expect(log, 'удаляют другой клип').toEqual([])
  stage.leave('u1')
  expect(log).toContainEqual(['dialog.close'])
  expect(dialog.open).toBe(false)
  expect(session.getSnapshot().selectedKey).toBeNull()
})
