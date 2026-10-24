import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MusicPickActions, MusicPickHeader } from './MusicSelection'

const pick = { artist: 'Mira', title: 'Night Drive', volume: 0.65, clipVolume: 0.2,
  burn: false, tiktok: 'https://www.tiktok.com/music/example' }

describe('music selection components', () => {
  afterEach(() => { vi.useRealTimers() })

  it('renders controlled volume sliders and reports edits', () => {
    const onVolumeChange = vi.fn()
    const { container } = render(<MusicPickHeader pick={pick} onVolumeChange={onVolumeChange} />)
    expect(container.querySelector('.clip__music-pick-name')).toHaveTextContent('Mira — Night Drive')
    expect(container.querySelector('[data-music-out="volume"]')).toHaveTextContent('65%')
    expect(container.querySelector('[data-music-out="clipVolume"]')).toHaveTextContent('20%')
    expect(container.querySelector('[data-music="volume"]')).toHaveValue('0.65')
    fireEvent.change(container.querySelector('[data-music="clipVolume"]')!, { target: { value: '0.4' } })
    expect(onVolumeChange).toHaveBeenCalledWith('clipVolume', 0.4)
  })

  it('keeps try toggle and optional burn control wired', () => {
    const onTry = vi.fn()
    const onCopy = vi.fn()
    const onBurnChange = vi.fn()
    const { container, rerender } = render(<MusicPickActions pick={pick} onTry={onTry} onCopy={onCopy} onBurnChange={onBurnChange} />)
    expect(container.querySelector('.clip__music-burn')).toBeNull()
    rerender(<MusicPickActions pick={pick} burnAllowed trying onTry={onTry} onCopy={onCopy} onBurnChange={onBurnChange} />)
    expect(container.querySelector('.clip__music-try')).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(container.querySelector('.clip__music-try')!)
    expect(onTry).toHaveBeenCalledOnce()
    fireEvent.click(container.querySelector('[data-music-burn]')!)
    expect(onBurnChange).toHaveBeenCalledWith(true)
    expect(container.querySelector('.clip__music-tiktok')).toHaveAttribute('href', pick.tiktok)
  })

  it('shows temporary successful copy feedback and resets it after 1600ms', async () => {
    vi.useFakeTimers()
    const onCopy = vi.fn().mockResolvedValue(true)
    render(<MusicPickActions pick={pick} onCopy={onCopy} onTry={() => {}} onBurnChange={() => {}} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Скопировать название' })) })
    expect(onCopy).toHaveBeenCalledOnce()
    expect(screen.getByRole('button', { name: 'Скопировано' })).toBeInTheDocument()
    act(() => { vi.advanceTimersByTime(1600) })
    expect(screen.getByRole('button', { name: 'Скопировать название' })).toBeInTheDocument()
  })
})
