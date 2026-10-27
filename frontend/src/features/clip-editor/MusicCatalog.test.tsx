import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import MusicCatalog from './MusicCatalog'

const tracks = [
  { id: 'track-1', title: 'Night Drive', artist: 'Mira', position: 1, preview: 'https://example.test/preview.mp3', cover: 'https://example.test/cover.jpg' },
  { id: 'track-2', title: 'Soft Light', artist: 'Noah', position: 2 },
]

describe('MusicCatalog', () => {
  it('reports search edits and selection/listen actions, disabling tracks without previews', () => {
    const onQueryChange = vi.fn()
    const onPick = vi.fn()
    const onListen = vi.fn()
    const { container } = render(<MusicCatalog query="night" onQueryChange={onQueryChange} tracks={tracks} pickedId="track-1" onPick={onPick} onListen={onListen} />)

    fireEvent.change(container.querySelector('.clip__music-q')!, { target: { value: 'night drive' } })
    expect(onQueryChange).toHaveBeenCalledWith('night drive')
    expect(screen.getByRole('button', { name: 'Выбран' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Выбрать' }))
    expect(onPick).toHaveBeenCalledWith('track-2')
    fireEvent.click(screen.getByRole('button', { name: 'Слушать: Mira — Night Drive' }))
    expect(onListen).toHaveBeenCalledWith('track-1')
    expect(screen.getByRole('button', { name: 'Слушать: Noah — Soft Light' })).toBeDisabled()
  })

  it('shows loading and translated errors in the list', () => {
    const { rerender, container } = render(<MusicCatalog loading />)
    expect(container.querySelector('.clip__music-list')).toHaveAttribute('aria-busy', 'true')
    expect(container.querySelector('.clip__music-note')).toHaveTextContent('Загружаю чарт')
    rerender(<MusicCatalog error="search" />)
    expect(container.querySelector('.clip__music-note')).toHaveTextContent('Поиск сейчас недоступен')
    expect(container.querySelector('.clip__music-note')).toHaveClass('is-error')
  })

  it('shows the more action and Deezer chart attribution with stale metadata', () => {
    const onShowMore = vi.fn()
    const { container } = render(
      <MusicCatalog
        tracks={tracks} showMoreCount={7} onShowMore={onShowMore} heading="Сейчас популярно"
        sourceInfo={{ show: true, updatedAt: 0, stale: true }}
      />,
    )
    expect(container.querySelector('.clip__music-listhead')).toHaveTextContent('Сейчас популярно')
    fireEvent.click(screen.getByRole('button', { name: 'Показать ещё 7' }))
    expect(onShowMore).toHaveBeenCalledOnce()
    const sourceLink = screen.getByRole('link', { name: 'Deezer' })
    expect(sourceLink).toHaveAttribute('href', 'https://www.deezer.com/')
    expect(container.querySelector('.clip__music-source')).toHaveTextContent('данные могли устареть')
  })
})
