import { act, fireEvent, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ClipMedia from './ClipMedia'
import { clipTitleStore } from './clipTitleStore'
import { clipTitleProfileStore } from './clipTitleProfileStore'
import { titleStyleStore } from './titleStyleStore'
import { titleOverlayViewStore } from './titleOverlayViewStore'
import { titleStyleMetaStore } from './titleStyleMetaStore'
import { colorGradeStore } from './colorGradeStore'
import { colorPreviewStore } from './colorPreviewStore'
import * as versionStore from './versionStore'

const props = {
  domKey: 'clip-1',
  isVertical: true,
  fileId: 'file-7',
  bakedGrade: '{"exposure":0.2}',
  preload: 'metadata' as const,
  src: '/media/clip.mp4',
}

describe('ClipMedia', () => {
  beforeEach(() => { clipTitleProfileStore.ensure('clip-1', 'bold') })
  afterEach(() => {
    versionStore.clearAll(); clipTitleStore.clearAll(); clipTitleProfileStore.clearAll()
    titleStyleStore.clear(); titleOverlayViewStore.clearAll()
    colorGradeStore.clear(); colorPreviewStore.clearAll()
    titleStyleMetaStore.set(null)
  })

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
    vi.stubGlobal('IntersectionObserver', class {
      observe() {}
      disconnect() {}
    })
    clipTitleStore.ensure('clip-1', '<img src=x onerror="bad"> & title')
    const { container } = render(<ClipMedia {...props} isVertical={false} preload="none" />)
    const preview = container.querySelector('.clip__preview-box')!
    const video = container.querySelector('video')!

    expect(preview).toHaveClass('clip__preview-box--h')
    expect(video).toHaveClass('clip__player--h')
    expect(video).toHaveAttribute('preload', 'none')
    expect(container.querySelector('.clip__title-overlay-text')?.textContent).toContain('<IMG')
    expect(container.querySelector('.clip__title-overlay-text img')).toBeNull()
    vi.unstubAllGlobals()
  })

  it('keeps the video node stable on a same-prop rerender', () => {
    const { container, rerender } = render(<ClipMedia {...props} />)
    const video = container.querySelector('video')

    rerender(<ClipMedia {...props} />)

    expect(container.querySelector('video')).toBe(video)
  })

  it('shows an intro on pause and hides it after its duration while playing', () => {
    titleStyleStore.ensure('clip-1', { mode: 'intro', duration: 2.5 }, null)
    const { container } = render(<ClipMedia {...props} />)
    const video = container.querySelector('video')!
    const overlay = container.querySelector('.clip__title-overlay')!
    Object.defineProperty(video, 'paused', { configurable: true, value: false })
    video.currentTime = 3
    fireEvent.timeUpdate(video)
    expect(overlay).toHaveClass('is-hidden')
    fireEvent.pause(video)
    expect(overlay).not.toHaveClass('is-hidden')
    act(() => titleStyleStore.set('clip-1', { mode: 'static', duration: 2.5 }))
    fireEvent.timeUpdate(video)
    expect(overlay).not.toHaveClass('is-hidden')
  })

  it('owns the video filter while color and baked file state change', () => {
    colorGradeStore.set('clip-1', { brightness: 0.2, contrast: 1, saturation: 1, gamma: 1 })
    colorPreviewStore.set('clip-1', { bakedGrade: '{"brightness":0.3}', cleanBase: false })
    const { container } = render(<ClipMedia {...props} />)
    const video = container.querySelector('video')!
    expect(video.style.filter).toContain('brightness(0.923)')
    act(() => colorPreviewStore.setCleanBase('clip-1', true))
    expect(video.style.filter).toContain('brightness(1.200)')
    act(() => colorGradeStore.change('clip-1', 'brightness', 0.3))
    expect(video.style.filter).toContain('brightness(1.300)')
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

  it('owns every overlay class and style across unrelated React renders', () => {
    clipTitleStore.ensure('clip-1', 'Первое')
    titleStyleStore.ensure('clip-1', { colour: '#00ff00', size: 1, outline: 4, shadow: 2,
      plate: false, position: 'bottom', duration: 2.5, mode: 'intro' }, null)
    titleStyleMetaStore.set({
      profiles: { bold: {} }, base_size: { bold: 108 }, em_scale: 0.64,
    })
    const { container } = render(<ClipMedia {...props} />)
    const layer = container.querySelector<HTMLElement>('.clip__title-overlay')!
    const video = container.querySelector('video')
    expect(layer.dataset.position).toBe('bottom')
    expect(layer.style.getPropertyValue('--title-ink')).toBe('#00ff00')
    act(() => {
      titleOverlayViewStore.setFrameWidth('clip-1', 300)
      titleOverlayViewStore.setHidden('clip-1', true)
      titleStyleStore.setOff('clip-1', true)
    })
    expect(layer).toHaveClass('is-hidden', 'is-off')
    expect(layer.style.getPropertyValue('--title-size')).not.toBe('')
    act(() => clipTitleStore.set('clip-1', 'Второе'))
    expect(layer).toHaveClass('is-hidden', 'is-off')
    expect(layer).toHaveTextContent('ВТОРОЕ')
    expect(container.querySelector('video')).toBe(video)
    act(() => titleOverlayViewStore.setHidden('clip-1', false))
    expect(layer).not.toHaveClass('is-hidden')
    expect(layer).toHaveClass('is-off')
  })

  it('recalculates a mounted overlay when style metadata arrives later', () => {
    titleStyleStore.ensure('clip-1', { colour: '#ffffff', size: 1, outline: 4, shadow: 2,
      plate: false, position: 'center', duration: 2.5, mode: 'intro' }, null)
    titleOverlayViewStore.setFrameWidth('clip-1', 300)
    const { container } = render(<ClipMedia {...props} />)
    const layer = container.querySelector<HTMLElement>('.clip__title-overlay')!
    const video = container.querySelector('video')
    expect(layer.style.getPropertyValue('--title-line')).toBe('1.563')
    expect(layer.style.getPropertyValue('--title-size')).toBe('19.20px')

    act(() => titleStyleMetaStore.set({
      base_size: { bold: 200 }, em_scales: { bold: 0.5 },
    }))
    expect(layer.style.getPropertyValue('--title-line')).toBe('2.000')
    expect(layer.style.getPropertyValue('--title-size')).toBe('27.78px')
    expect(container.querySelector('video')).toBe(video)
  })

  it('measures the player width for the title size, again after a view reset, and stops on unmount', () => {
    let width = 540
    const rect = vi.spyOn(HTMLVideoElement.prototype, 'getBoundingClientRect')
      .mockImplementation(() => ({ width }) as DOMRect)
    const observers: { callback: () => void, targets: Element[], disconnected: boolean }[] = []
    vi.stubGlobal('ResizeObserver', class {
      entry: { callback: () => void, targets: Element[], disconnected: boolean }
      constructor(callback: () => void) { observers.push(this.entry = { callback, targets: [], disconnected: false }) }
      observe(target: Element) { this.entry.targets.push(target) }
      disconnect() { this.entry.disconnected = true }
    })
    try {
      const { container, unmount } = render(<ClipMedia {...props} />)
      expect(titleOverlayViewStore.getSnapshot('clip-1').frameWidth).toBe(540)
      const live = observers.filter(observer => !observer.disconnected)
      expect(live).toHaveLength(1)
      const [watcher] = live as [typeof observers[number]]
      expect(watcher.targets).toEqual([container.querySelector('.clip__preview-box'), container.querySelector('video')])
      width = 300
      act(() => watcher.callback())
      expect(titleOverlayViewStore.getSnapshot('clip-1').frameWidth).toBe(300)
      act(() => titleOverlayViewStore.reset('clip-1'))
      expect(titleOverlayViewStore.getSnapshot('clip-1').frameWidth, 'a fresh card is measured again').toBe(300)
      unmount()
      expect(observers.every(observer => observer.disconnected)).toBe(true)
    } finally {
      rect.mockRestore()
      vi.unstubAllGlobals()
    }
  })
})
