import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import ClipTile from './ClipTile.jsx'

const props = {
  domKey: 'clip-1', hero: true, vertical: true, mainUrl: '/media/clip.mp4#t=0.1',
  fileId: 'file-1', rank: 3, title: 'A <script>alert("x")</script> & title',
  eventTime: '00:12', duration: 4.5, secondsLabel: 's', sourceName: 'ML',
  marks: [
    { text: 'Also in chat' },
    { text: 'Vertical unavailable', kind: 'warn' },
    { text: 'New', kind: 'new' },
    { text: 'Weaker moment', title: 'Found by a second search' },
  ],
  openLabel: 'Open: rank 3. Clip title', replaceLabel: 'Replace: rank 3. Clip title',
  deleteLabel: 'Delete: rank 3. Clip title', replaceTitle: 'Replace clip', deleteTitle: 'Delete clip',
}

describe('ClipTile', () => {
  it('renders accessible actions, marks, media attributes, and escaped title text', () => {
    const { container } = render(<div className="cliptile"><ClipTile {...props} /></div>)

    expect(screen.getByRole('button', { name: props.openLabel })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: props.replaceLabel })).toHaveAttribute('title', props.replaceTitle)
    expect(screen.getByRole('button', { name: props.deleteLabel })).toHaveAttribute('title', props.deleteTitle)

    const video = container.querySelector('video')
    expect(video).toHaveAttribute('preload', 'none')
    expect((video as HTMLVideoElement).muted).toBe(true)
    expect(video).toHaveAttribute('playsinline')
    expect(video).toHaveAttribute('tabindex', '-1')
    expect(video).toHaveAttribute('data-file-id', props.fileId)
    expect(video).toHaveAttribute('src', props.mainUrl)
    expect(container.querySelector('.cliptile__frame')).toHaveClass('cliptile__frame--v')

    expect(screen.getByText('Vertical unavailable')).toHaveClass('cliptile__mark--warn')
    expect(screen.getByText('New')).toHaveClass('cliptile__mark--new')
    expect(screen.getByText('Weaker moment')).toHaveAttribute('title', 'Found by a second search')
    expect(screen.getByText('Also in chat')).toHaveClass('cliptile__mark')
    expect(screen.getByText(props.title)).toBeInTheDocument()
    expect(container.querySelector('script')).not.toBeInTheDocument()
    expect(within(container).getByText('ML')).toHaveClass('cliptile__src')
  })

  it('omits the source label when no source is present', () => {
    const { container } = render(<div className="cliptile"><ClipTile {...props} sourceName="" marks={[]} /></div>)
    expect(container.querySelector('.cliptile__src')).not.toBeInTheDocument()
    expect(container.querySelectorAll('.cliptile__mark')).toHaveLength(0)
  })
})
