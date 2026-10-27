import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import ConnectedFramePanel from './ConnectedFramePanel'
import { ClipFileLinksStore } from './clipFileLinksStore'
import * as framingStore from './framingStore'

describe('ConnectedFramePanel', () => {
  it('shows mode, crop, version badge and request status from the shared store', () => {
    framingStore.clear()
    framingStore.ensure('clip-a', { vertical_used: 'smart' })
    const links = new ClipFileLinksStore()
    links.ensure('clip-a', { wideUrl: '/files/run/clip.mp4', originalUrl: '', verticalUrl: '', subtitleUrl: '' })
    const onModeChange = vi.fn()
    const { container, unmount } = render(<ConnectedFramePanel store={framingStore}
      domKey="clip-a" links={links} onModeChange={onModeChange}
      onRerender={() => {}} />)

    expect(container.querySelector('[data-mode="smart"]')).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(container.querySelector('[data-mode="manual"]')!)
    expect(framingStore.get('clip-a')?.mode).toBe('manual')
    expect(onModeChange).toHaveBeenCalledOnce()
    expect(container.querySelector('.clip__crop-editor')).not.toHaveClass('hidden')
    const source = container.querySelector('.clip__crop-source')
    expect(source).toHaveAttribute('src', '/files/run/clip.clean.mp4#t=0.1')
    act(() => { links.patch('clip-a', { wideUrl: '/files/run/clip.mp4?t=9' }) })
    expect(source, 'the crop editor follows the active file link').toHaveAttribute('src', '/files/run/clip.clean.mp4?t=9#t=0.1')

    act(() => framingStore.setCrop('clip-a', { x: 0.1, y: 0.2, width: 0.4, height: 0.6 }))
    expect(container.querySelector('.clip__crop-box')).toHaveStyle({ left: '10.00%', top: '20.00%' })
    fireEvent.click(screen.getByRole('button', { name: 'По центру 9:16' }))
    expect(framingStore.get('clip-a')?.manual_crop).toEqual(framingStore.DEFAULT_MANUAL_CROP)

    act(() => {
      framingStore.update('clip-a', { active_version: 'v2', badge: 'v2 (manual)' })
      framingStore.setUi('clip-a', { kind: 'busy', text: 'Кадрирую…' }, true)
    })
    expect(container.querySelector('[data-framing-badge]')).toHaveTextContent('v2 (manual)')
    expect(screen.getByRole('button', { name: 'Кадрирую…' })).toBeDisabled()
    expect(container.querySelector('.clip__framing-status')).toHaveTextContent('Кадрирую…')

    unmount()
    framingStore.clear()
  })
})
