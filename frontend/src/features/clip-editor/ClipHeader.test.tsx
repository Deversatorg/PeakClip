import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ClipHeader from './ClipHeader'
import { clipFileLinksStore } from './clipFileLinksStore'

describe('ClipHeader', () => {
  afterEach(() => {
    clipFileLinksStore.clearAll()
    delete (window as Window & { translations?: Record<string, Record<string, string>> }).translations
  })

  it('renders legacy metadata and tags using translations and source labels', () => {
    (window as Window & { translations?: Record<string, Record<string, string>> }).translations = { ru: { js_rank_src_chat: 'Чат', js_rank: 'Место', js_timecode: 'в исходнике', js_sec: 'с', js_lines: 'строк' } }
    clipFileLinksStore.ensure('clip-1', { wideUrl: 'wide.mp4', originalUrl: 'original.mp4',
      verticalUrl: 'vertical.mp4', subtitleUrl: 'sub.vtt' })
    const { container } = render(<ClipHeader domKey="clip-1" rank={2} source="chat" eventTime="01:23" durationSeconds={12}
      subtitleLines={3} hero twin={{ source: 'ml', rank: 1 }} missedVertical
      titleValue="Заголовок" candidateId="candidate" runId="run" styleId="classic" />)

    expect(screen.getByLabelText('Чат, Место 2')).toHaveTextContent('#2')
    expect(container.querySelector('.clip__facts')).toHaveTextContent('01:23 в исходнике12 с3 строк')
    expect(container.querySelector('.clip__tags')).toHaveTextContent('Сильнейший сигнал зрителей')
    expect(container.querySelector('.clip__tags')).toHaveTextContent('Также в топе ML · #1')
    const input = screen.getByLabelText('Название') as HTMLInputElement
    expect(input).toHaveValue('Заголовок')
    expect(input).toHaveAttribute('id', 'cliptitle-clip-1')
    expect(input).toHaveAttribute('data-clip-id', 'clip-1')
    expect(input).toHaveAttribute('data-candidate-id', 'candidate')
    expect(input).toHaveAttribute('data-run-id', 'run')
    expect(input).toHaveAttribute('data-url', 'wide.mp4')
    expect(input).toHaveAttribute('data-orig-url', 'original.mp4')
    expect(input).toHaveAttribute('data-vurl', 'vertical.mp4')
    expect(input).toHaveAttribute('data-sub', 'sub.vtt')
    expect(input).toHaveAttribute('data-style', 'classic')
  })

  it('keeps the title input uncontrolled and forwards title events', () => {
    const onInput = vi.fn()
    const onKeyDown = vi.fn()
    const { rerender } = render(<ClipHeader domKey="clip-x" rank={1} eventTime="00:01" durationSeconds={8}
      titleValue="Initial" onTitleInput={onInput} onTitleKeyDown={onKeyDown} />)
    const input = screen.getByLabelText('Название') as HTMLInputElement
    fireEvent.input(input, { target: { value: 'Edited' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    rerender(<ClipHeader domKey="clip-x" rank={1} eventTime="00:01" durationSeconds={8}
      titleValue="Imperatively changed" onTitleInput={onInput} onTitleKeyDown={onKeyDown} />)

    expect(input).toHaveValue('Edited')
    expect(onInput).toHaveBeenCalledTimes(1)
    expect(onKeyDown).toHaveBeenCalledTimes(1)
    expect(input).toHaveAttribute('placeholder', 'Название клипа...')
  })

  it('updates file attributes from the store without replacing a typed title', () => {
    clipFileLinksStore.ensure('clip-live', { wideUrl: '/files/v1.mp4', originalUrl: '/files/original.mp4',
      verticalUrl: '/files/v1-vertical.mp4', subtitleUrl: '/files/v1.ass' })
    render(<ClipHeader domKey="clip-live" rank={1} eventTime="00:01" durationSeconds={8}
      titleValue="Initial" />)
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
})
