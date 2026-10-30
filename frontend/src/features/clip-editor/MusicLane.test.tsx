import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import MusicLane from './MusicLane'
import { MusicLaneStore } from './musicLaneStore'
import { MusicPickStore } from './musicPickStore'

describe('MusicLane', () => {
  it('renders late audio data, heads and keyboard trims from stores', () => {
    const picks = new MusicPickStore()
    const lanes = new MusicLaneStore()
    picks.set('clip-1', { id: 'track-1', artist: 'Mira', title: 'Song',
      volume: 0.6, clipVolume: 1, source: 'preview', duration: 30,
      start: 0, length: 9.1, offset: 0 })
    const onChange = vi.fn((pick, commit) => {
      picks.set('clip-1', pick)
      expect(commit).toBe(true)
    })
    const { container } = render(<MusicLane domKey="clip-1" picks={picks} lanes={lanes}
      clipLen={9.12} peak={null} onChange={onChange} onSolo={() => undefined} />)

    expect(container.querySelector('.clip__music-lane')).toHaveAttribute('data-state', 'loading')
    act(() => lanes.set('clip-1', { track: 'track-1', state: 'ready', text: 'Preview ready',
      shape: { id: 'track-1', duration: 30, peaks: [0.2, 0.8] } }))
    expect(screen.getByText('Preview ready')).toBeInTheDocument()
    expect(container.querySelector('.clip__music-lane')).toHaveAttribute('data-state', 'ready')
    expect(container.querySelector('[data-music-out="start"]')).toHaveTextContent('0:00.0–0:09.1 / 0:30')

    fireEvent.keyDown(screen.getByRole('slider', { name: 'Где музыка уходит' }), { key: 'ArrowLeft' })
    expect(onChange).toHaveBeenCalledOnce()
    expect(picks.getSnapshot('clip-1')?.length).toBeCloseTo(8.6)
    act(() => lanes.set('clip-1', { solo: true, clipAt: 2, trackAt: 3 }))
    expect(screen.getByRole('button', { name: 'Слушать фрагмент' })).toHaveAttribute('aria-pressed', 'true')
    expect(container.querySelector('.clip__music-over .clip__music-head')).not.toHaveAttribute('hidden')
    expect(container.querySelector('.clip__music-lane .clip__music-head')).not.toHaveAttribute('hidden')
  })
})
