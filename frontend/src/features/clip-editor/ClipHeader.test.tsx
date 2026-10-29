import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ClipHeader from './ClipHeader'
import { clipFileLinksStore } from './clipFileLinksStore'
import { clipTitleStore } from './clipTitleStore'
import { clipTitleProfileStore } from './clipTitleProfileStore'

describe('ClipHeader', () => {
  afterEach(() => {
    clipFileLinksStore.clearAll()
    clipTitleStore.clearAll()
    clipTitleProfileStore.clearAll()
    delete (window as Window & { translations?: Record<string, Record<string, string>> }).translations
  })

  it('renders legacy metadata and tags using translations and source labels', () => {
    (window as Window & { translations?: Record<string, Record<string, string>> }).translations = { ru: { js_rank_src_chat: 'Чат', js_rank: 'Место', js_timecode: 'в исходнике', js_sec: 'с', js_lines: 'строк' } }
    clipFileLinksStore.ensure('clip-1', { wideUrl: 'wide.mp4', originalUrl: 'original.mp4',
      verticalUrl: 'vertical.mp4', subtitleUrl: 'sub.vtt' })
    clipTitleStore.ensure('clip-1', 'Заголовок')
    clipTitleProfileStore.ensure('clip-1', 'classic')
    const { container } = render(<ClipHeader domKey="clip-1" rank={2} source="chat" eventTime="01:23" durationSeconds={12}
      subtitleLines={3} hero twin={{ source: 'ml', rank: 1 }} missedVertical
      candidateId="candidate" runId="run" />)

    expect(screen.getByLabelText('Чат, Место 2')).toHaveTextContent('#2')
    expect(container.querySelector('.clip__facts')).toHaveTextContent('01:23 в исходнике12 с3 строк')
    expect(container.querySelector('.clip__tags')).toHaveTextContent('Сильнейший сигнал зрителей')
    expect(container.querySelector('.clip__tags')).toHaveTextContent('Также в топе ML · #1')
    const input = screen.getByLabelText('Название') as HTMLInputElement
    expect(input).toHaveValue('Заголовок')
    expect(input).toHaveAttribute('id', 'cliptitle-clip-1')
    expect(input).toHaveAttribute('maxlength', '200')
    expect(input).toHaveAttribute('data-clip-id', 'clip-1')
    expect(input).toHaveAttribute('data-candidate-id', 'candidate')
    expect(input).toHaveAttribute('data-run-id', 'run')
    expect(input).toHaveAttribute('data-url', 'wide.mp4')
    expect(input).toHaveAttribute('data-orig-url', 'original.mp4')
    expect(input).toHaveAttribute('data-vurl', 'vertical.mp4')
    expect(input).toHaveAttribute('data-sub', 'sub.vtt')
    expect(input).toHaveAttribute('data-style', 'classic')
  })

  it('keeps the typed title in the store, shows store writes and forwards title events', () => {
    clipTitleStore.ensure('clip-x', 'Initial')
    const onInput = vi.fn(() => clipTitleStore.getSnapshot('clip-x'))
    const onKeyDown = vi.fn()
    const { rerender } = render(<ClipHeader domKey="clip-x" rank={1} eventTime="00:01" durationSeconds={8}
      onTitleInput={onInput} onTitleKeyDown={onKeyDown} />)
    const input = screen.getByLabelText('Название') as HTMLInputElement
    expect(input).toHaveValue('Initial')
    fireEvent.input(input, { target: { value: 'Edited' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    rerender(<ClipHeader domKey="clip-x" rank={1} eventTime="00:01" durationSeconds={8}
      onTitleInput={onInput} onTitleKeyDown={onKeyDown} />)

    expect(input).toHaveValue('Edited')
    expect(clipTitleStore.getSnapshot('clip-x')).toBe('Edited')
    expect(onInput).toHaveBeenCalledTimes(1)
    // The handler runs after the store has the new text.
    expect(onInput).toHaveReturnedWith('Edited')
    act(() => { clipTitleStore.set('clip-x', 'From burn') })
    expect(screen.getByLabelText('Название')).toBe(input)
    expect(input).toHaveValue('From burn')
    expect(onKeyDown).toHaveBeenCalledTimes(1)
    expect(input).toHaveAttribute('placeholder', 'Название клипа...')
  })

  it('updates file attributes from the store without replacing a typed title', () => {
    clipFileLinksStore.ensure('clip-live', { wideUrl: '/files/v1.mp4', originalUrl: '/files/original.mp4',
      verticalUrl: '/files/v1-vertical.mp4', subtitleUrl: '/files/v1.ass' })
    clipTitleStore.ensure('clip-live', 'Initial')
    render(<ClipHeader domKey="clip-live" rank={1} eventTime="00:01" durationSeconds={8} />)
    const input = screen.getByLabelText('Название') as HTMLInputElement
    fireEvent.input(input, { target: { value: 'Edited' } })
    act(() => { clipFileLinksStore.patch('clip-live', { wideUrl: '/files/v2.mp4',
      verticalUrl: '/files/v2-vertical.mp4', subtitleUrl: '/files/v2.ass' }) })
    expect(screen.getByLabelText('Название')).toBe(input)
    expect(input).toHaveValue('Edited')
    expect(input).toHaveAttribute('data-url', '/files/v2.mp4')
    expect(input).toHaveAttribute('data-orig-url', '/files/original.mp4')
    expect(input).toHaveAttribute('data-vurl', '/files/v2-vertical.mp4')
    expect(input).toHaveAttribute('data-sub', '/files/v2.ass')
  })

  it('projects a changed title profile without replacing the input', () => {
    clipTitleProfileStore.ensure('clip-profile', 'classic')
    render(<ClipHeader domKey="clip-profile" rank={1} eventTime="00:01" durationSeconds={8} />)
    const input = screen.getByLabelText('Название')
    act(() => { clipTitleProfileStore.set('clip-profile', 'editorial_serif') })
    expect(screen.getByLabelText('Название')).toBe(input)
    expect(input).toHaveAttribute('data-style', 'editorial_serif')
  })
})
