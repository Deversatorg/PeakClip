import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import ConnectedFramePanel from './ConnectedFramePanel'
import * as framingStore from './framingStore'

describe('ConnectedFramePanel', () => {
  it('shows mode, crop, version badge and request status from the shared store', () => {
    framingStore.clear()
    framingStore.ensure('clip-a', { vertical_used: 'smart' })
    const onModeChange = vi.fn()
    const { container, unmount } = render(<ConnectedFramePanel store={framingStore}
      domKey="clip-a" cleanWideUrl="/files/clean.mp4" onModeChange={onModeChange}
      onRerender={() => {}} />)

    expect(container.querySelector('[data-mode="smart"]')).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(container.querySelector('[data-mode="manual"]')!)
    expect(framingStore.get('clip-a')?.mode).toBe('manual')
    expect(onModeChange).toHaveBeenCalledOnce()
    expect(container.querySelector('.clip__crop-editor')).not.toHaveClass('hidden')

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
