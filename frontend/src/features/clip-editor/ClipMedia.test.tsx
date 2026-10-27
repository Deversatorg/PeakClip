import { act, fireEvent, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ClipMedia from './ClipMedia'
import { clipTitleStore } from './clipTitleStore'
import * as versionStore from './versionStore'

const props = {
  domKey: 'clip-1',
  isVertical: true,
  fileId: 'file-7',
  bakedGrade: '{"exposure":0.2}',
  preload: 'metadata' as const,
  src: '/media/clip.mp4',
  styleId: 'bold',
}

describe('ClipMedia', () => {
  afterEach(() => { versionStore.clearAll(); clipTitleStore.clearAll() })

  it('renders the legacy media structure, orientation, and video attributes', () => {
    clipTitleStore.ensure('clip-1', 'A title')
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
    expect(media.querySelector('.clip__title-overlay-text')).toHaveTextContent('A TITLE')
    expect(media.lastElementChild).toHaveClass('clip__vers')
    expect(media.lastElementChild).toHaveAttribute('hidden')
  })

  it('escapes title text and renders horizontal mode with no preload', () => {
    clipTitleStore.ensure('clip-1', '<img src=x onerror="bad"> & title')
    const { container } = render(<ClipMedia {...props} isVertical={false} preload="none" />)
    const preview = container.querySelector('.clip__preview-box')!
    const video = container.querySelector('video')!

    expect(preview).toHaveClass('clip__preview-box--h')
    expect(video).toHaveClass('clip__player--h')
    expect(video).toHaveAttribute('preload', 'none')
    expect(container.querySelector('.clip__title-overlay-text')?.textContent).toContain('<IMG')
    expect(container.querySelector('.clip__title-overlay-text img')).toBeNull()
  })

  it('keeps the video node stable on a same-prop rerender', () => {
    const { container, rerender } = render(<ClipMedia {...props} />)
    const video = container.querySelector('video')

    rerender(<ClipMedia {...props} />)

    expect(container.querySelector('video')).toBe(video)
  })

  it('updates versions and switch status without replacing the video node', () => {
    const onVersionSwitch = vi.fn()
    const { container } = render(<ClipMedia {...props} onVersionSwitch={onVersionSwitch} />)
    const video = container.querySelector('video')
    act(() => versionStore.setVersions('clip-1', [
      { version_id: 'v1', kind: 'original' }, { version_id: 'v2', kind: 'burn' },
    ], 'v1'))
    fireEvent.click(container.querySelector('.clip__ver[data-version-id="v2"]')!)
    expect(onVersionSwitch).toHaveBeenCalledWith('v2')
    act(() => versionStore.setUi('clip-1', { busy: true, status: 'Переключаю…' }))
    expect(container.querySelector('.clip__vers-status')).toHaveClass('is-busy')
    expect(container.querySelector('video')).toBe(video)
  })

  it('follows the title store without replacing the video', () => {
    clipTitleStore.ensure('clip-1', 'Первое')
    const { container } = render(<ClipMedia {...props} />)
    const video = container.querySelector('video')
    act(() => { clipTitleStore.set('clip-1', 'Второе название') })
    expect(container.querySelector('.clip__title-overlay-text')).toHaveTextContent('ВТОРОЕ НАЗВАНИЕ')
    expect(container.querySelector('video')).toBe(video)
  })
})
