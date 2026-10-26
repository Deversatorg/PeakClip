import { createElement } from 'react'
import { flushSync } from 'react-dom'
import ClipToasts from './ClipToasts'
import { createToastStore } from './toastStore'
import { renderInto } from './nodeRoot'

export const clipToasts = createToastStore()

/** Показать сообщение сразу: вызывающий может тут же искать его в разметке. */
export function showToastIn(box, text, options) {
  renderInto(box, createElement(ClipToasts, { store: clipToasts }))
  let handle
  flushSync(() => { handle = clipToasts.show(text, options) })
  // Снятие тоже сразу: «Отменить» убирает сообщение до перерисовки колоды.
  return { remove: () => flushSync(() => handle.remove()) }
}
