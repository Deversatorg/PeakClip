import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import ConnectedFootageCatalog from './ConnectedFootageCatalog'
import { FootageCatalogController } from './footageCatalogController'
import { FootageSelectionStore } from './footageSelectionStore'

it('shows loaded tiles, category changes, upload status and selected item from stores', async () => {
  const controller = new FootageCatalogController({ fetchCatalog: vi.fn().mockResolvedValue({
    items: [{ id: 'preset-a', title: 'Game clip', category: 'games', kind: 'preset' }],
    links: true, upload_mb: 250,
  }) })
  const selectionStore = new FootageSelectionStore()
  controller.ensure('card')
  const { container } = render(<ConnectedFootageCatalog controller={controller}
    selectionStore={selectionStore} domKey="card" onPick={() => undefined}
    onDelete={async () => true} onAdded={() => undefined} />)

  await act(async () => { await controller.load('card') })
  expect(screen.getByText('Game clip')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Игры' }))
  expect(container.querySelector('[data-cat="games"]')).toHaveAttribute('aria-pressed', 'true')

  act(() => selectionStore.setPick('card', { id: 'preset-a', title: 'Game clip',
    position: 'bottom', share: 0.45, focus: 0.5, start: 0, volume: 0 }))
  expect(container.querySelector('[data-foot-id="preset-a"].clip__foot-tilebtn')).toHaveAttribute('aria-pressed', 'true')

  fireEvent.click(screen.getByRole('button', { name: 'Своё' }))
  expect(container.querySelector('.clip__foot-add')).not.toHaveAttribute('hidden')
  act(() => controller.setUploadStatus('card', { text: 'Готовлю', kind: 'busy' }))
  expect(container.querySelector('.clip__foot-addstatus')).toHaveTextContent('Готовлю')
})
