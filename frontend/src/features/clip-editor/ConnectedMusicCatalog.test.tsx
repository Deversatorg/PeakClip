import { act, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import ConnectedMusicCatalog from './ConnectedMusicCatalog'
import { MusicCatalogController } from './musicCatalogController'

it('renders chart results and query changes directly from controller snapshots', async () => {
  const controller = new MusicCatalogController({
    fetchTrends: vi.fn().mockResolvedValue({ tracks: [
      { id: 'one', artist: 'Mira', title: 'First', preview: '/first.mp3' },
      { id: 'two', artist: 'Noah', title: 'Second', preview: '/second.mp3' },
    ] }),
    search: vi.fn().mockResolvedValue({ tracks: [] }),
  })
  controller.ensure('card')
  const { container } = render(<ConnectedMusicCatalog controller={controller} domKey="card"
    onQueryChange={(query: string) => controller.setQuery('card', query)}
    onShowMore={() => controller.fill('card', true)} onPick={() => undefined}
    onListen={() => undefined} pickedId={null} playingId={null} firstCount={1} />)

  await act(async () => { await controller.fill('card') })
  expect(screen.getByText('First')).toBeInTheDocument()
  expect(screen.queryByText('Second')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Показать ещё 1' })).toBeInTheDocument()

  await act(async () => { await controller.fill('card', true) })
  expect(screen.getByText('Second')).toBeInTheDocument()

  act(() => controller.setQuery('card', 'night'))
  expect(container.querySelector('.clip__music-q')).toHaveValue('night')
})
