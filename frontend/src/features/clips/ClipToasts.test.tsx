import { act, render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ClipToasts from './ClipToasts'
import { createToastStore } from './toastStore'
import { clipToastBox, placeClipToasts, showToastIn } from './toastHost'

afterEach(() => { document.body.innerHTML = '' })

it('«Отменить» отдаёт странице ключ отложенного удаления; сообщение без ключа кнопки не имеет', () => {
  const store = createToastStore()
  const onUndo = vi.fn()
  const { container } = render(<ClipToasts store={store} onUndo={onUndo} />)
  act(() => {
    store.show('Клип удалён', { undoKey: 'job-1:u1', undoLabel: 'Отменить', undoMs: 5000 })
    store.show('Новый клип готов')
  })
  const buttons = container.querySelectorAll<HTMLElement>('.cliptoast__undo')
  expect(buttons).toHaveLength(1)
  expect(buttons[0]!.dataset.undoKey).toBe('job-1:u1')
  buttons[0]!.click()
  expect(onUndo.mock.calls).toEqual([['job-1:u1']])
})

it('у старого сообщения «Отменить» работает и после показа следующего', () => {
  const box = document.createElement('div')
  document.body.appendChild(box)
  const onUndo = vi.fn()
  const first = showToastIn(box, 'Клип удалён', { undoKey: 'job-1:u1', undoLabel: 'Отменить', undoMs: 5000 }, onUndo)
  const second = showToastIn(box, 'Режу замену', {}, onUndo)
  box.querySelector<HTMLElement>('.cliptoast__undo')!.click()
  expect(onUndo.mock.calls).toEqual([['job-1:u1']])
  first.remove()
  second.remove()
  expect(box.querySelector('.cliptoast')).toBeNull()
})

it('контейнер сообщений один на страницу, объявляется читалке и создаётся в body', () => {
  const first = clipToastBox(null)
  expect(first.id).toBe('clipToasts')
  expect(first.className).toBe('cliptoasts')
  expect(first.getAttribute('role')).toBe('status')
  expect(first.getAttribute('aria-live')).toBe('polite')
  expect(first.parentElement).toBe(document.body)
  expect(clipToastBox(null)).toBe(first)
  expect(document.querySelectorAll('#clipToasts')).toHaveLength(1)
})

it('пока окно клипа открыто, контейнер живёт в нём; закрыто — возвращается в body', () => {
  const dialog = document.createElement('dialog')
  document.body.appendChild(dialog)
  placeClipToasts(dialog)
  expect(document.getElementById('clipToasts'), 'контейнера ещё нет — ставить нечего').toBeNull()

  dialog.setAttribute('open', '')
  const box = clipToastBox(dialog)
  expect(box.parentElement, 'новый контейнер сразу в открытом окне').toBe(dialog)
  const shown = showToastIn(box, 'Клип удалён', { undoKey: 'job-1:u1', undoLabel: 'Отменить', undoMs: 5000 }, () => undefined)

  dialog.removeAttribute('open')
  placeClipToasts(dialog)
  expect(box.parentElement).toBe(document.body)
  expect(box.querySelector('.cliptoast__undo'), 'сообщение переехало вместе с контейнером').not.toBeNull()

  dialog.setAttribute('open', '')
  placeClipToasts(dialog)
  expect(box.parentElement).toBe(dialog)
  shown.remove()
})
