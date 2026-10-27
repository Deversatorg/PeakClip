import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'
import ClipCardShell from './ClipCardShell'

/** Mounts a React card body while the result list still owns article ordering.
 * Child panel roots must be released before dispose is called.
 */
export function createClipCardShellHost() {
  const roots = new WeakMap()

  function make(entry) {
    const model = entry.model
    const card = document.createElement('article')
    card.className = model.className
    card.dataset.clipKey = model.domKey
    card.dataset.serverKey = model.serverKey
    card.dataset.candidate = model.candidate
    card.dataset.runId = model.runId
    card.dataset.rank = String(model.rank)
    card.dataset.srcName = model.sourceName
    card.dataset.eventSec = String(model.eventSeconds)
    card.dataset.words = model.words ? '1' : ''
    card.dataset.clipSig = entry.sig
    const root = createRoot(card)
    flushSync(() => root.render(createElement(ClipCardShell, model)))
    roots.set(card, root)
    return card
  }

  function dispose(card) {
    const root = roots.get(card)
    if (!root) return
    root.unmount()
    roots.delete(card)
  }

  function disposeAll(list) {
    list?.querySelectorAll('.clip').forEach(dispose)
  }

  return { make, dispose, disposeAll }
}

export const clipCardShellHost = createClipCardShellHost()
