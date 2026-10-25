import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import ConnectedSubtitlePanel from './ConnectedSubtitlePanel'
import { SubtitleSelectionStore } from './subtitleSelectionStore'

it('updates the mounted panel when a clip choice changes outside React', () => {
  const store = new SubtitleSelectionStore()
  store.set('clip-a', { enabled: true, style: 'tiktok_classic', position: 'auto' })
  const { rerender } = render(<ConnectedSubtitlePanel store={store} domKey="clip-a" onChange={() => undefined} />)
  expect(screen.getByRole('button', { name: 'Субтитры в кадре' })).toHaveAttribute('aria-pressed', 'true')

  act(() => store.set('clip-a', { enabled: false, style: 'marker_box', position: 'top' }))
  expect(screen.getByRole('button', { name: 'Субтитры в кадре' })).toHaveAttribute('aria-pressed', 'false')
  expect(screen.getByRole('button', { name: 'Вверху' })).toHaveAttribute('aria-pressed', 'true')

  rerender(<ConnectedSubtitlePanel store={store} domKey="clip-a" note="Вшито" onChange={() => undefined} />)
  expect(screen.getByText('Вшито')).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: 'Субтитры в кадре' }))
  expect(store.get('clip-a')).toEqual({ enabled: false, style: 'marker_box', position: 'top' })
})
