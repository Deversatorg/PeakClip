import { act, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { ConnectedMusicPickActions, ConnectedMusicPickHeader } from './ConnectedMusicSelection'
import { MusicPickStore } from './musicPickStore'

it('updates the pick header and actions when the editor saves a new selection', () => {
  const store = new MusicPickStore()
  const onVolumeChange = vi.fn()
  render(<>
    <ConnectedMusicPickHeader store={store} domKey="clip-a" onVolumeChange={onVolumeChange} />
    <ConnectedMusicPickActions store={store} domKey="clip-a" onTry={() => undefined}
      onCopy={async () => true} onBurnChange={() => undefined} />
  </>)
  expect(screen.queryByText('Artist — Song')).not.toBeInTheDocument()

  act(() => store.set('clip-a', { id: 'track-a', artist: 'Artist', title: 'Song',
    tiktok: 'https://music.test/song', volume: 0.5, clipVolume: 1 }))
  expect(screen.getByText('Artist — Song')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Примерить на клипе/ })).toBeInTheDocument()
  expect(screen.getByText('50%')).toBeInTheDocument()

  act(() => store.clear())
  expect(screen.queryByText('Artist — Song')).not.toBeInTheDocument()
})
