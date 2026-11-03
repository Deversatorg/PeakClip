import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import BurnAllButton from './BurnAllButton'
import { createBatchBurnStore } from './batchBurnStore'

it('asks before burning, offers a cancel, then shows the run and its result', () => {
  const store = createBatchBurnStore({ later: () => 0, cancel: () => {} })
  let burns = 0
  store.setPort({ burnAll: () => { burns++ } })
  render(<div><BurnAllButton store={store} /></div>)
  const button = () => screen.getByRole('button', { name: /Вшить|Точно|Вшиваю|Вшито/ })
  expect(button()).toHaveTextContent('Вшить во все клипы')
  expect(button()).toHaveAttribute('id', 'burnAllTitlesBtn')
  expect(document.querySelector('.btn--burn-all-cancel')).toBeNull()

  fireEvent.click(button())
  expect(button()).toHaveTextContent('Точно вшить во все видео?')
  expect(button()).toHaveClass('btn', 'btn--burn-all', 'is-armed')
  fireEvent.click(screen.getByRole('button', { name: 'Отмена' }))
  expect(button()).toHaveTextContent('Вшить во все клипы')
  expect(button()).not.toHaveClass('is-armed')

  fireEvent.click(button())
  fireEvent.click(button())
  expect(burns).toBe(1)
  act(() => { store.start('Вшиваю (0/2)…') })
  expect(button()).toBeDisabled()
  expect(button()).toHaveClass('is-burning')
  expect(button()).toHaveTextContent('Вшиваю (0/2)…')
  act(() => { store.finish('✓ Вшито во все клипы (2)', true) })
  expect(button()).toBeEnabled()
  expect(button()).toHaveClass('is-success')
  expect(button()).not.toHaveClass('is-burning')
})
