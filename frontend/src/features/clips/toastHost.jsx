import { createElement } from 'react'
import { flushSync } from 'react-dom'
import ClipToasts from './ClipToasts'
import { createToastStore } from './toastStore'
import { renderInto } from './nodeRoot'

export const clipToasts = createToastStore()

/** Показать сообщение сразу: вызывающий может тут же искать его в разметке.
 *  onUndo — что делает «Отменить» любого сообщения в контейнере; страница
 *  передаёт его при каждом показе, поэтому у старых сообщений он не теряется. */
export function showToastIn(box, text, options, onUndo) {
  renderInto(box, createElement(ClipToasts, { store: clipToasts, onUndo }))
  let handle
  flushSync(() => { handle = clipToasts.show(text, options) })
  // Снятие тоже сразу: «Отменить» убирает сообщение до перерисовки колоды.
  return { remove: () => flushSync(() => handle.remove()) }
}

/* Контейнер сообщений один на страницу и объявляется читалке: плитка
   исчезла, и сказать «клип удалён» больше негде (6.3д; раньше — legacy.js).
   dialog — окно клипа страницы или null. */
export function clipToastBox(dialog) {
  let box = document.getElementById('clipToasts')
  if (!box) {
    box = document.createElement('div')
    box.id = 'clipToasts'
    box.className = 'cliptoasts'
    box.setAttribute('role', 'status')
    box.setAttribute('aria-live', 'polite')
    document.body.appendChild(box)
  }
  placeClipToasts(dialog)
  return box
}

/* Окно клипа — модальный <dialog>: он рисуется поверх всей страницы, а всё
   вне его недоступно. Сообщение «Отменить», оставленное в body, оказалось бы
   под окном, и нажать его было бы нельзя. Поэтому контейнер живёт в окне,
   пока оно открыто, и возвращается в body, когда закрыто. */
export function placeClipToasts(dialog) {
  const box = document.getElementById('clipToasts')
  if (!box) return
  const host = dialog && dialog.open ? dialog : document.body
  if (box.parentElement !== host) host.appendChild(box)
}
