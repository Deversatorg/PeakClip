import { act, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { ConnectedFootageGrid, ConnectedFootageSelection } from './ConnectedFootageSelection'
import { FootageSelectionStore } from './footageSelectionStore'

it('updates selection, library marker and status from one store', () => {
  const store = new FootageSelectionStore()
  const { container } = render(<>
    <ConnectedFootageSelection store={store} domKey="card" onPosition={() => undefined}
      onValue={() => undefined} onRemove={() => undefined} />
    <ConnectedFootageGrid store={store} domKey="card" category="games"
      items={[{ id: 'preset-a', title: 'Game clip', category: 'games', kind: 'preset' }]}
      onPick={() => undefined} onDelete={() => undefined} onShowOwn={() => undefined}
      loading={false} error={false} />
  </>)
  expect(container.querySelector('.clip__foot-pick')).toHaveAttribute('hidden')

  act(() => store.setPick('card', { id: 'preset-a', title: 'Game clip',
    position: 'bottom', share: 0.45, focus: 0.5, start: 0, volume: 0 }))
  expect(screen.getByText('Вставка для этого клипа')).toBeInTheDocument()
  expect(container.querySelector('.clip__foot-pick-name')).toHaveTextContent('Game clip')
  expect(container.querySelector('[data-foot-id="preset-a"].clip__foot-tilebtn')).toHaveAttribute('aria-pressed', 'true')

  act(() => store.setStatus('card', { text: 'Готовлю ролик', kind: 'busy' }))
  expect(container.querySelector('.clip__foot-status')).toHaveTextContent('Готовлю ролик')
  act(() => store.setPick('card', null))
  expect(container.querySelector('.clip__foot-pick')).toHaveAttribute('hidden')
  expect(container.querySelector('[data-foot-id="preset-a"].clip__foot-tilebtn')).toHaveAttribute('aria-pressed', 'false')
})
