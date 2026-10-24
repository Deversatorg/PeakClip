import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import SubtitlePanel from './SubtitlePanel'
import type { SubtitleState } from './subtitleModel'

const initial: SubtitleState = { enabled: true, style: 'tiktok_classic', position: 'auto' }

describe('SubtitlePanel', () => {
  beforeEach(() => {
    ;(window as Window & { translations?: Record<string, Record<string, string>> }).translations = {
      ru: { js_subs_toggle: 'Субтитры в кадре' }, en: { js_subs_toggle: 'Subtitles on screen' },
    }
  })

  afterEach(() => {
    vi.restoreAllMocks()
    delete (window as Window & { translations?: Record<string, Record<string, string>> }).translations
  })

  it('reflects enabled and disabled states in the legacy controls', () => {
    const onChange = vi.fn()
    const { rerender, container } = render(<SubtitlePanel state={initial} onChange={onChange} />)
    expect(screen.getByRole('button', { name: 'Субтитры в кадре' })).toHaveAttribute('aria-pressed', 'true')
    expect(container.querySelector('.clip__subs')).not.toHaveClass('is-off')
    expect(screen.getAllByRole('group')).toHaveLength(2)
    expect(screen.getAllByRole('group')[0]).not.toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: 'Субтитры в кадре' }))
    expect(onChange).toHaveBeenCalledWith({ kind: 'toggle' })
    rerender(<SubtitlePanel state={{ ...initial, enabled: false }} onChange={onChange} />)
    expect(container.querySelector('.clip__subs')).toHaveClass('is-off')
    expect(screen.getByRole('button', { name: 'Субтитры в кадре' })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getAllByRole('group')[0]).toBeDisabled()
  })

  it('emits style and position actions and shows the supplied note', () => {
    const onChange = vi.fn()
    const { container } = render(<SubtitlePanel state={initial} note="No speech found" onChange={onChange} />)
    fireEvent.click(container.querySelector('[data-sub-style="tiktok_classic"]')!)
    expect(onChange).toHaveBeenCalledWith({ kind: 'style', value: 'tiktok_classic' })
    fireEvent.click(screen.getByRole('button', { name: 'Внизу' }))
    expect(onChange).toHaveBeenLastCalledWith({ kind: 'position', value: 'bottom' })
    expect(screen.getByText('No speech found')).toBeVisible()
    expect(screen.getByText('No speech found')).toHaveClass('clip__subs-note')
  })

  it('updates translated labels after a language event', () => {
    render(<SubtitlePanel state={initial} onChange={() => undefined} />)
    expect(screen.getByRole('button', { name: 'Субтитры в кадре' })).toBeInTheDocument()
    act(() => {
      window.dispatchEvent(new CustomEvent('peakclip:lang', { detail: { lang: 'en' } }))
    })
    expect(screen.getByRole('button', { name: 'Subtitles on screen' })).toBeInTheDocument()
  })
})
