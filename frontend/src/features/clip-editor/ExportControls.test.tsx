import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ExportControls from './ExportControls'
import type { ExportControlsProps } from './ExportControls'

function props(overrides: Partial<ExportControlsProps> = {}): ExportControlsProps {
  return {
    href: '/clip.mp4', filename: 'clip.mp4', fmt: '9:16', hasUnbaked: true,
    decorNote: 'В файл ляжет: музыка', busy: false, batchBusy: false,
    otherUnbakedCount: 2, open: false, onOpenChange: vi.fn(), onPrimary: vi.fn(),
    onBurn: vi.fn(), onBurnAll: vi.fn(), onSource: vi.fn(), ...overrides,
  }
}

describe('ExportControls', () => {
  afterEach(() => {
    delete (window as Window & { translations?: Record<string, Record<string, string>> }).translations
  })

  it('keeps the legacy footer classes and delegates the primary action without navigating or bubbling', () => {
    const onPrimary = vi.fn()
    const parentClick = vi.fn()
    const { container } = render(<div onClick={parentClick}><ExportControls {...props({ onPrimary })} /></div>)
    const link = screen.getByRole('link', { name: 'Вшить и скачать 9:16' })

    expect(container.querySelector('.clip__cta .clip__dl .clip__download')).toHaveAttribute('href', '/clip.mp4')
    expect(link).toHaveAttribute('download', 'clip.mp4')
    expect(container.querySelector('.clip__dl-note')).toHaveTextContent('В файл ляжет: музыка')
    fireEvent.click(link)
    expect(onPrimary).toHaveBeenCalledOnce()
    expect(parentClick).not.toHaveBeenCalled()
  })

  it('marks a busy primary action disabled and disables the menu during batch work', () => {
    const onPrimary = vi.fn()
    const { rerender } = render(<ExportControls {...props({ busy: true, batchBusy: true, onPrimary })} />)
    expect(screen.getByRole('link')).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByRole('link')).toHaveClass('is-busy')
    expect(screen.getByRole('link')).toHaveTextContent('Вшиваю…')
    fireEvent.click(screen.getByRole('link'))
    expect(onPrimary).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: /Ещё:/ })).toBeDisabled()

    rerender(<ExportControls {...props({ hasUnbaked: false, decorNote: '', otherUnbakedCount: 0 })} />)
    expect(screen.getByRole('link')).toHaveTextContent('Скачать 9:16')
    expect(screen.getByRole('link')).not.toHaveAttribute('aria-disabled')
    expect(screen.getByRole('button', { name: /Ещё:/ })).not.toBeDisabled()
    expect(document.querySelector('.clip__dl-note')).toHaveAttribute('hidden')
  })

  it('opens with the first enabled item focused, supports menu navigation and invokes the chosen action', () => {
    const onOpenChange = vi.fn()
    const onBurn = vi.fn()
    const initial = props({ onOpenChange, onBurn })
    const { rerender } = render(<ExportControls {...initial} />)
    fireEvent.click(screen.getByRole('button', { name: /Ещё:/ }))
    expect(onOpenChange).toHaveBeenCalledWith(true)

    rerender(<ExportControls {...initial} open />)
    const burn = screen.getByRole('menuitem', { name: /Только вшить/ })
    const all = screen.getByRole('menuitem', { name: /Вшить во все клипы/ })
    const source = screen.getByRole('menuitem', { name: /Скачать исходник/ })
    expect(burn).toHaveFocus()
    fireEvent.keyDown(burn, { key: 'ArrowDown' })
    expect(all).toHaveFocus()
    fireEvent.keyDown(all, { key: 'End' })
    expect(source).toHaveFocus()
    fireEvent.keyDown(source, { key: 'Home' })
    expect(burn).toHaveFocus()
    fireEvent.click(burn)
    expect(onOpenChange).toHaveBeenLastCalledWith(false)
    expect(onBurn).toHaveBeenCalledOnce()
  })

  it('closes on Escape without bubbling and returns focus to the more button', () => {
    const onOpenChange = vi.fn()
    const parentKey = vi.fn()
    const { rerender } = render(<div onKeyDown={parentKey}><ExportControls {...props({ open: true, onOpenChange })} /></div>)
    const first = screen.getByRole('menuitem', { name: /Только вшить/ })
    fireEvent.keyDown(first, { key: 'Escape' })
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(parentKey).not.toHaveBeenCalled()
    rerender(<div onKeyDown={parentKey}><ExportControls {...props({ open: false, onOpenChange })} /></div>)
    expect(screen.getByRole('button', { name: /Ещё:/ })).toHaveFocus()
  })

  it('closes on outside pointer input and disables burn-all when no clips need baking', () => {
    const onOpenChange = vi.fn()
    render(<><ExportControls {...props({ open: true, hasUnbaked: false, otherUnbakedCount: 0, onOpenChange })} /><button>Elsewhere</button></>)
    expect(screen.getByRole('menuitem', { name: /Вшить во все клипы/ })).toBeDisabled()
    expect(screen.queryByRole('menuitem', { name: /Только вшить/ })).not.toBeInTheDocument()
    fireEvent.pointerDown(screen.getByRole('button', { name: 'Elsewhere' }))
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })
})
