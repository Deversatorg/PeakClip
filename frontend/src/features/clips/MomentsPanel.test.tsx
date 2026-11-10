import { render } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import MomentsPanel from './MomentsPanel'

const labels = {
  title: 'Свободные моменты', close: 'Закрыть', empty: 'Пусто', note: 'Заметка',
  add: 'Добавить', replace: 'Заменить', target: 'Какой клип заменить', instead: 'Поставить вместо…',
}
const row = { candidateId: 'c<4>', when: '20:10', share: 75, strength: 'Сила: 75%', facts: ['30 с'], chat: ['<b>gg</b>'] }

it('рисует строки с теми же классами, что ловит legacy.js, и текстом без разметки', () => {
  const { container } = render(<MomentsPanel view={{ kind: 'list', labels, rows: [row],
    choices: [{ key: 'u1', label: '1. Клип' }] }} />)
  const item = container.querySelector('li.clipmoment')!
  expect(item.getAttribute('data-candidate-id')).toBe('c<4>')
  expect(item.querySelector('.clipmoment__bar')?.getAttribute('style')).toBe('width: 75%;')
  expect(item.querySelector('.clipmoment__strength')?.getAttribute('aria-label')).toBe('Сила: 75%')
  expect(item.querySelector('.clipmoment__chat li')?.textContent).toBe('<b>gg</b>')
  expect(item.querySelector('.clipmoment__chat b')).toBeNull()
  const select = item.querySelector<HTMLSelectElement>('select.clipmoment__target')!
  expect(Array.from(select.options, (o) => [o.value, o.textContent])).toEqual([['', 'Поставить вместо…'], ['u1', '1. Клип']])
  expect(select.value).toBe('')
  expect(container.querySelector('.clipmoments__close')?.getAttribute('aria-label')).toBe('Закрыть')
})

it('без вариантов замены — только «Добавить»; пустой список — заметка вместо списка', () => {
  const { container, rerender } = render(<MomentsPanel view={{ kind: 'list', labels, rows: [row], choices: [] }} />)
  expect(container.querySelector('.clipmoment__replace')).toBeNull()
  expect(container.querySelector('.clipmoment__add')?.textContent).toBe('Добавить')
  rerender(<MomentsPanel view={{ kind: 'list', labels, rows: [], choices: null }} />)
  expect(container.querySelector('.clipmoments__list')).toBeNull()
  expect(container.querySelector('.clipmoments__note')?.textContent).toBe('Пусто')
  expect(container.querySelector('.clipmoments__head')).not.toBeNull()
})

it('загрузка и ошибка — одна строка без шапки', () => {
  const { container, rerender } = render(<MomentsPanel view={{ kind: 'loading', text: 'Загружаю' }} />)
  expect(container.innerHTML).toBe('<p class="clipmoments__note">Загружаю</p>')
  rerender(<MomentsPanel view={{ kind: 'error', text: 'Сбой' }} />)
  expect(container.innerHTML).toBe('<p class="clipmoments__note clipmoments__note--error">Сбой</p>')
})

it('нажатия уходят странице: крестик закрывает, «Добавить» и «Заменить» отдают свою кнопку', () => {
  const actions = { close: vi.fn(), pick: vi.fn() }
  const { container } = render(<MomentsPanel actions={actions} view={{ kind: 'list', labels, rows: [row],
    choices: [{ key: 'u1', label: '1. Клип' }] }} />)
  container.querySelector<HTMLElement>('.clipmoments__close')!.click()
  const add = container.querySelector<HTMLElement>('.clipmoment__add')!
  const replace = container.querySelector<HTMLElement>('.clipmoment__replace')!
  add.click()
  replace.click()
  expect(actions.close).toHaveBeenCalledOnce()
  expect(actions.pick.mock.calls).toEqual([[add, 'add'], [replace, 'replace']])
})
