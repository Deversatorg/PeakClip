import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ClipTabs from './ClipTabs'

const tabs = [
  { id: 'title', labelKey: 'js_tab_title', label: 'Заголовок', summary: { value: 'Снизу · ×1.00', style: 'color:#fff;-webkit-text-stroke:1px #000;', on: true }, clearLabel: 'Убрать заголовок из видео' },
  { id: 'color', labelKey: 'js_tab_color', label: 'Цвет', summary: { value: 'Яркость', style: 'filter:brightness(1.1)', on: false } },
  { id: 'music', labelKey: 'js_tab_music', label: 'Музыка', summary: { value: 'Artist — Song', on: true }, clearLabel: 'Убрать трек' },
]

describe('ClipTabs', () => {
  afterEach(() => {
    delete (window as Window & { translations?: Record<string, Record<string, string>> }).translations
  })

  it('renders translated disclosure buttons with legacy ids, summaries and preview styles', () => {
    (window as Window & { translations?: Record<string, Record<string, string>> }).translations = {
      ru: { js_tabs_label: 'Настройки клипа', js_tab_title: 'Переведенный заголовок' },
    }
    const { container } = render(<ClipTabs domKey="clip-a" tabs={tabs} active="title" onSelect={vi.fn()} onClear={vi.fn()} />)

    expect(screen.getByText('Настройки клипа')).toHaveAttribute('id', 'cliptabs-clip-a')
    expect(container.querySelector('.clip__tabs')).toHaveAttribute('role', 'group')
    expect(container.querySelector('.clip__tabs')).toHaveAttribute('aria-labelledby', 'cliptabs-clip-a')
    expect(screen.getByRole('button', { name: /Переведенный заголовок/ })).toHaveAttribute('id', 'cliptab-clip-a-title')
    expect(screen.getByRole('button', { name: /Переведенный заголовок/ })).toHaveAttribute('aria-controls', 'clippanel-clip-a-title')
    expect(screen.getByRole('button', { name: /Переведенный заголовок/ })).toHaveAttribute('aria-expanded', 'true')
    expect(container.querySelector('.clip__tab-pv--title')).toHaveStyle({ color: '#fff', WebkitTextStroke: '1px #000' })
    expect(container.querySelector('.clip__tab--title')).toHaveClass('is-on', 'has-x')
    expect(container.querySelector('.clip__tab-x[aria-label="Убрать трек"]')).not.toHaveAttribute('hidden')
  })

  it('selects tabs from clicks and moves focus with arrow and boundary keys', () => {
    const onSelect = vi.fn()
    render(<ClipTabs domKey="clip-b" tabs={tabs} active={null} onSelect={onSelect} onClear={vi.fn()} />)
    const title = screen.getByRole('button', { name: /Заголовок/ })
    const color = screen.getByRole('button', { name: /Цвет/ })
    const music = screen.getByRole('button', { name: /Музыка/ })

    fireEvent.click(color)
    expect(onSelect).toHaveBeenCalledWith('color')
    title.focus()
    fireEvent.keyDown(title, { key: 'ArrowLeft' })
    expect(music).toHaveFocus()
    fireEvent.keyDown(music, { key: 'Home' })
    expect(title).toHaveFocus()
    fireEvent.keyDown(title, { key: 'End' })
    expect(music).toHaveFocus()
    fireEvent.keyDown(music, { key: 'ArrowRight' })
    expect(title).toHaveFocus()
    expect(onSelect).toHaveBeenCalledTimes(1)
  })

  it('calls clear with the tab id and sibling button element', () => {
    const onClear = vi.fn()
    render(<ClipTabs domKey="clip-c" tabs={tabs} active={null} onSelect={vi.fn()} onClear={onClear} />)
    const clear = screen.getByRole('button', { name: 'Убрать заголовок из видео' })
    fireEvent.click(clear)
    expect(onClear).toHaveBeenCalledWith('title', clear)
  })
})
