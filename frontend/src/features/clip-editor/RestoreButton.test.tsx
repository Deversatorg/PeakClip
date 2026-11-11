import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import RestoreButton from './RestoreButton'
import { RestoreStore } from './restoreStore'

it('the first click asks, the second restores; busy says so and is disabled', () => {
  const store = new RestoreStore()
  store.reset('k', true)
  const onRestore = vi.fn()
  render(<RestoreButton domKey="k" label="Вернуть исходное видео" onRestore={onRestore} store={store} />)
  const button = screen.getByRole('button')
  expect(button).toHaveTextContent('Вернуть исходное видео')
  expect(button).toHaveClass('btn', 'btn--sm', 'btn--ghost', 'clip__restore')
  expect(button).not.toHaveClass('hidden')
  fireEvent.click(button)
  expect(onRestore).not.toHaveBeenCalled()
  expect(button).toHaveTextContent('Вернуть? Вшитый заголовок пропадёт, название станет прежним')
  expect(button).toHaveClass('is-armed')
  fireEvent.click(button)
  expect(onRestore).toHaveBeenCalledWith('k', button)
  act(() => { store.setBusy('k', true) })
  expect(button).toHaveTextContent('Возвращаю…')
  expect(button).toBeDisabled()
  act(() => { store.idle('k'); store.setVisible('k', false) })
  expect(button).toHaveTextContent('Вернуть исходное видео')
  expect(button).toHaveClass('hidden')
  expect(button).not.toHaveClass('is-armed')
})
