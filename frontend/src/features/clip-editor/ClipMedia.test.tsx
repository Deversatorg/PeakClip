import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import ClipMedia from './ClipMedia'

const props = {
  domKey: 'clip-1',
  isVertical: true,
  fileId: 'file-7',
  bakedGrade: '{"exposure":0.2}',
  preload: 'metadata' as const,
  src: '/media/clip.mp4',
  styleId: 'bold',
  titleDisplay: 'A title',
}

describe('ClipMedia', () => {
  it('renders the legacy media structure, orientation, and video attributes', () => {
    const { container } = render(<ClipMedia {...props} />)
    const media = container.querySelector('.clip__media')!
    const preview = media.querySelector('.clip__preview-box')!
    const video = media.querySelector('video')!

    expect(preview).toHaveClass('clip__preview-box--v')
    expect(preview).toHaveAttribute('data-clip-id', 'clip-1')
    expect(video).toHaveClass('clip__player', 'clip__player--v')
    expect(video).toHaveAttribute('data-file-id', 'file-7')
    expect(video).toHaveAttribute('data-baked-grade', props.bakedGrade)
    expect(video).toHaveAttribute('preload', 'metadata')
    expect(video).toHaveAttribute('src', '/media/clip.mp4')
    expect(video).toHaveAttribute('controls')
    expect(video).toHaveAttribute('playsinline')
    expect(media.querySelector('.clip__composite-mount')).toBeInTheDocument()
    expect(media.querySelector('.clip__title-overlay')).toHaveAttribute('data-style', 'bold')
    expect(media.querySelector('.clip__title-overlay')).toHaveAttribute('aria-hidden', 'true')
    expect(media.querySelector('.clip__title-overlay-text')).toHaveTextContent('A title')
    expect(media.lastElementChild).toHaveClass('clip__vers-mount')
  })

  it('escapes title text and renders horizontal mode with no preload', () => {
    const { container } = render(<ClipMedia {...props} isVertical={false} preload="none" titleDisplay={'<img src=x onerror="bad"> & title'} />)
    const preview = container.querySelector('.clip__preview-box')!
    const video = container.querySelector('video')!

    expect(preview).toHaveClass('clip__preview-box--h')
    expect(video).toHaveClass('clip__player--h')
    expect(video).toHaveAttribute('preload', 'none')
    expect(container.querySelector('.clip__title-overlay-text')).toHaveTextContent('<img src=x onerror="bad"> & title')
    expect(container.querySelector('.clip__title-overlay-text img')).toBeNull()
  })

  it('keeps the video node stable on a same-prop rerender', () => {
    const { container, rerender } = render(<ClipMedia {...props} />)
    const video = container.querySelector('video')

    rerender(<ClipMedia {...props} />)

    expect(container.querySelector('video')).toBe(video)
  })
})
