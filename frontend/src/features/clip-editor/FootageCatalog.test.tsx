import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import FootageCatalog, { FootageCategoryChips, FootageGrid } from './FootageCatalog'

const items = [
  { id: 'preset/a', title: 'Game clip', category: 'games', kind: 'preset' },
  { id: 'u_own', title: 'My video', category: 'own', kind: 'own' },
  { id: 'other', title: 'Other clip', category: 'other', kind: 'preset' },
]

afterEach(() => vi.useRealTimers())

describe('FootageCatalog', () => {
  it('filters tiles, encodes thumbnail ids, and marks the selected item', () => {
    const onPick = vi.fn()
    const { container } = render(<FootageGrid items={items} category="games" pickedId="preset/a" onPick={onPick} />)
    expect(screen.getByText('Game clip')).toBeInTheDocument()
    expect(screen.queryByText('My video')).not.toBeInTheDocument()
    expect(container.querySelector('.clip__foot-tile')).toHaveClass('is-picked')
    expect(container.querySelector('img')).toHaveAttribute('src', '/api/footage/preset%2Fa/thumb')
    expect(container.querySelector('[data-foot-id="preset/a"].clip__foot-tilebtn')).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: /Game clip/ }))
    expect(onPick).toHaveBeenCalledWith('preset/a')
  })

  it('reports category changes and opens the own upload tile action', () => {
    const onCategory = vi.fn(), onShowOwn = vi.fn()
    const { container } = render(<FootageCatalog items={items} category="all" onCategory={onCategory} onShowOwn={onShowOwn} />)
    fireEvent.click(screen.getByRole('button', { name: 'Игры' }))
    expect(onCategory).toHaveBeenCalledWith('games')
    expect(container.querySelector('[data-cat="all"]')).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Своё видео или фото' }))
    expect(onShowOwn).toHaveBeenCalledOnce()
  })

  it('requires a second delete click, disables during the request, and resets after failure', async () => {
    let finish!: (result: boolean) => void
    const onDelete = vi.fn(() => new Promise<boolean>(resolve => { finish = resolve }))
    render(<FootageGrid items={items} category="own" onDelete={onDelete} />)
    fireEvent.click(screen.getByRole('button', { name: 'Удалить: My video' }))
    expect(onDelete).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Точно удалить?: My video' }))
    expect(onDelete).toHaveBeenCalledWith('u_own')
    expect(screen.getByRole('button', { name: 'Удалить: My video' })).toBeDisabled()
    await act(async () => finish(false))
    expect(screen.getByRole('button', { name: 'Удалить: My video' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: 'Удалить: My video' }))
    expect(screen.getByRole('button', { name: 'Точно удалить?: My video' })).toBeEnabled()
  })

  it('clears the two-click delete confirmation after four seconds', () => {
    vi.useFakeTimers()
    render(<FootageGrid items={items} category="own" />)
    fireEvent.click(screen.getByRole('button', { name: 'Удалить: My video' }))
    expect(screen.getByRole('button', { name: 'Точно удалить?: My video' })).toBeInTheDocument()
    act(() => vi.advanceTimersByTime(4000))
    expect(screen.getByRole('button', { name: 'Удалить: My video' })).toBeInTheDocument()
  })

  it('shows loading and error states', () => {
    const { rerender, container } = render(<FootageGrid loading />)
    expect(container.querySelector('.clip__foot-grid')).toHaveAttribute('aria-busy', 'true')
    expect(screen.getByText(/Загружаю библиотеку/)).toBeInTheDocument()
    rerender(<FootageGrid error />)
    expect(screen.getByRole('alert')).toHaveClass('is-error')
  })

  it('shows empty state and only includes present categories plus all and own', () => {
    const { container } = render(<>
      <FootageCategoryChips items={items.slice(0, 1)} />
      <FootageGrid items={[]} category="games" />
    </>)
    expect(screen.getByText(/Здесь пока пусто/)).toBeInTheDocument()
    expect(container.querySelector('[data-cat="all"]')).toBeInTheDocument()
    expect(container.querySelector('[data-cat="own"]')).toBeInTheDocument()
    expect(container.querySelector('[data-cat="games"]')).toBeInTheDocument()
    expect(container.querySelector('[data-cat="press"]')).not.toBeInTheDocument()
  })

  it('keeps the add-own tile when the all category has no items', () => {
    const { container } = render(<FootageGrid items={[]} category="all" />)
    expect(container.querySelector('.clip__foot-plus')).toBeInTheDocument()
    expect(container.querySelector('.clip__foot-note')).not.toBeInTheDocument()
  })

  it('shows a teaser after a short focus delay and releases the video on blur', () => {
    vi.useFakeTimers()
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
    const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
    const load = vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {})
    const { container } = render(<FootageGrid items={items} category="games" />)
    const tile = container.querySelector('.clip__foot-tilebtn[data-foot-id="preset/a"]') as HTMLElement
    fireEvent.focus(tile)
    act(() => vi.advanceTimersByTime(100))
    expect(tile.querySelector('.clip__foot-teaser'), 'a pass over the grid does not start loads').toBeNull()
    act(() => vi.advanceTimersByTime(60))
    const video = tile.querySelector('video.clip__foot-teaser') as HTMLVideoElement
    expect(video).toHaveAttribute('src', '/api/footage/preset%2Fa/teaser')
    expect(video.muted && video.loop).toBe(true)
    expect(play).toHaveBeenCalledOnce()
    fireEvent.playing(video)
    expect(video).toHaveClass('is-on')
    fireEvent.blur(tile)
    expect(tile.querySelector('.clip__foot-teaser')).toBeNull()
    expect(pause).toHaveBeenCalled()
    expect(load).toHaveBeenCalled()
    expect(video.hasAttribute('src'), 'the download is released, not only the node').toBe(false)
    vi.restoreAllMocks()
  })

  it('shows no teaser when the system asks for reduced motion', () => {
    vi.useFakeTimers()
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
    vi.stubGlobal('matchMedia', (query: string) => ({ matches: query.includes('reduce') }))
    const { container } = render(<FootageGrid items={items} category="games" />)
    const tile = container.querySelector('.clip__foot-tilebtn[data-foot-id="preset/a"]') as HTMLElement
    fireEvent.focus(tile)
    act(() => vi.advanceTimersByTime(500))
    expect(tile.querySelector('.clip__foot-teaser')).toBeNull()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })
})
