import { act, render } from '@testing-library/react'
import { expect, it } from 'vitest'
import ClipsCount from './ClipsCount'
import { createClipsCountStore } from './clipsCountStore'

it('число прыгает при каждой смене и молчит при том же; пустое — без прыжка', () => {
  const store = createClipsCountStore()
  const { container } = render(<ClipsCount store={store} />)
  const node = () => container.querySelector<HTMLElement>('#clipsCount')!
  expect(node().textContent).toBe('')
  expect(node().className).toBe('clipshead__count')

  act(() => store.set(1))
  const first = node()
  expect(first.textContent).toBe('1')
  expect(first.className).toBe('clipshead__count is-bump')

  act(() => store.set(1))
  expect(node(), 'то же число — тот же узел, анимация не начинается заново').toBe(first)

  act(() => store.set(2))
  expect(node(), 'новое число — новый узел, анимация с начала').not.toBe(first)
  expect(node().textContent).toBe('2')

  act(() => store.set(null))
  expect(node().textContent).toBe('')
  expect(node().className).toBe('clipshead__count')
})

it('ноль — тоже число, а с уходом формы число пропадает', () => {
  const store = createClipsCountStore()
  const view = render(<ClipsCount store={store} />)
  act(() => store.set(0))
  expect(view.container.querySelector('#clipsCount')!.textContent).toBe('0')
  view.unmount()
  expect(store.getSnapshot()).toEqual({ text: '', bump: 0 })
})
