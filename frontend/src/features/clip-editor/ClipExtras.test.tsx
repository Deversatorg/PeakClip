import { fireEvent, render, screen } from '@testing-library/react'
import { act } from 'react'
import { describe, expect, it, vi } from 'vitest'
import ClipExtras from './ClipExtras'
import { clipFileLinksStore } from './clipFileLinksStore'

const labels = {
  description: 'Description',
  copy: 'Copy',
  copied: 'Copied',
  select: 'Select and copy',
  details: 'Details',
  moreFiles: 'More files',
}

describe('ClipExtras', () => {
  it('renders description and passes it to the async copy handler', async () => {
    const onCopy = vi.fn(async (_text: string) => true)
    render(<ClipExtras description={'A <script> & "quote"'} rows={[]} files={[]} labels={labels} onCopy={onCopy} />)

    expect(screen.getByText('A <script> & "quote"')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(onCopy).toHaveBeenCalledWith('A <script> & "quote"')
  })

  it('renders native details rows and downloadable alternative files', () => {
    render(<ClipExtras
      rows={[{ label: 'Format', value: '9:16' }]}
      files={[{ url: '/clips/alt.mp4?x=1&y=2', label: '9:16' }]}
      labels={labels}
      onCopy={vi.fn(async () => true)}
    />)

    expect(screen.getByText('Details').closest('details')).toBeInTheDocument()
    expect(screen.getByText('Format')).toBeInTheDocument()
    expect(screen.getByText('9:16', { selector: 'dd' })).toBeInTheDocument()
    const link = screen.getByRole('link', { name: '9:16' })
    expect(link).toHaveAttribute('href', '/clips/alt.mp4?x=1&y=2')
    expect(link).toHaveAttribute('download')
    expect(screen.getByText(/More files:/)).toBeInTheDocument()
  })

  it('keeps file links in sync with the active version without remounting', () => {
    clipFileLinksStore.patch('card-files', { wideUrl: '/files/v1.mp4', subtitleUrl: '/files/v1.srt' })
    const view = render(<ClipExtras domKey="card-files" files={[
      { url: '/files/v1.mp4', label: '16:9', kind: 'wide' },
      { url: '/files/v1.srt', label: 'Subtitles', kind: 'subtitle' },
    ]} labels={labels} onCopy={vi.fn(async () => true)} />)
    const videoLink = screen.getByRole('link', { name: '16:9' })
    const subtitleLink = screen.getByRole('link', { name: 'Subtitles' })
    expect(videoLink).toHaveAttribute('href', '/files/v1.mp4')
    act(() => clipFileLinksStore.patch('card-files', { wideUrl: '/files/v2.mp4', subtitleUrl: '/files/v2.srt' }))
    expect(screen.getByRole('link', { name: '16:9' })).toBe(videoLink)
    expect(videoLink).toHaveAttribute('href', '/files/v2.mp4')
    expect(subtitleLink).toHaveAttribute('href', '/files/v2.srt')
    view.unmount()
    clipFileLinksStore.clearAll()
  })

  it('selects the description and shows fallback feedback when copying fails', async () => {
    const onCopy = vi.fn(async (_text: string) => false)
    render(<ClipExtras description="Select me" rows={[]} files={[]} labels={labels} onCopy={onCopy} />)

    fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(await screen.findByRole('button', { name: 'Select and copy' })).toBeInTheDocument()
    expect(window.getSelection()?.toString()).toBe('Select me')
  })

  it('renders nothing when all sections are empty', () => {
    const { container } = render(<ClipExtras description="" rows={[]} files={[]} labels={labels} onCopy={vi.fn()} />)
    expect(container.firstChild).toBeNull()
  })
})
