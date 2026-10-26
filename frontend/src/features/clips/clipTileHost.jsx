import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'
import ClipTile from './ClipTile'
import PendingTile from './PendingTile'
import DeckGroup from './DeckGroup'

/** React-owned tile contents with an outer node retained by the deck reconciler. */
export function createClipTileHost() {
  const roots = new WeakMap()

  // Заготовка добавления: ключ — id операции, клип придёт с другим ключом.
  function makePending(entry) {
    const { domKey, working, vertical, label } = entry.pending
    const tile = document.createElement('div')
    tile.className = `cliptile cliptile--pending${working ? ' is-working' : ''}`
    tile.dataset.clipKey = domKey
    tile.setAttribute('aria-busy', 'true')
    tile.dataset.clipSig = entry.sig
    const root = createRoot(tile)
    flushSync(() => root.render(createElement(PendingTile, { vertical, label })))
    roots.set(tile, root)
    return tile
  }

  // Узлы колоды без ключа: заголовок группы и «Все клипы удалены». Состояния
  // у них нет, reconcileClips собирает их заново при каждой отрисовке.
  function makeNote(entry) {
    const node = document.createElement(entry.group ? 'div' : 'p')
    node.className = entry.group ? 'clips__group' : 'clipdeck__empty'
    const root = createRoot(node)
    flushSync(() => root.render(entry.group ? createElement(DeckGroup, entry.group) : entry.empty))
    roots.set(node, root)
    return node
  }

  function make(entry) {
    if (entry.pending) return makePending(entry)
    if (entry.group || entry.empty != null) return makeNote(entry)
    const model = entry.model
    const tile = document.createElement('div')
    tile.className = `cliptile${model.hero ? ' cliptile--top' : ''}`
    tile.dataset.clipKey = model.domKey
    tile.dataset.serverKey = model.serverKey
    tile.dataset.rank = String(model.rank)
    tile.dataset.srcName = model.sourceName
    tile.dataset.clipSig = entry.sig
    const root = createRoot(tile)
    flushSync(() => root.render(createElement(ClipTile, model)))
    roots.set(tile, root)
    return tile
  }

  function dispose(tile) {
    const root = roots.get(tile)
    if (!root) return
    root.unmount()
    roots.delete(tile)
  }

  function disposeAll(deck) {
    deck?.querySelectorAll('.cliptile, .clips__group, .clipdeck__empty').forEach(dispose)
  }

  return { make, dispose, disposeAll }
}

export const clipTileHost = createClipTileHost()
