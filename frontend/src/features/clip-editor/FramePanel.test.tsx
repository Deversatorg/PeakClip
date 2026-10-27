import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import FramePanel from './FramePanel'

const crop = { x: 0.25, y: 0, width: 0.5, height: 1 }
const props = {
  domKey: 'clip-1', mode: 'manual', crop, locked: true, cleanWideUrl: '/clean.mp4', status: { text: '', kind: '' }, busy: false,
  onModeChange: vi.fn(), onCropChange: vi.fn(), onLockChange: vi.fn(), onCenter: vi.fn(), onRerender: vi.fn(),
}

describe('FramePanel', () => {
  afterEach(() => {
    vi.clearAllMocks()
    delete (window as Window & { translations?: Record<string, Record<string, string>> }).translations
  })

  it('controls mode, lock, centering and rerender status', () => {
    const onModeChange = vi.fn()
    const onLockChange = vi.fn()
    const onCenter = vi.fn()
    const onRerender = vi.fn()
    const { container, rerender } = render(<FramePanel {...props} onModeChange={onModeChange} onLockChange={onLockChange} onCenter={onCenter} onRerender={onRerender} />)

    expect(container.querySelector('.clip__crop-source')).toHaveAttribute('src', '/clean.mp4#t=0.1')
    expect(screen.getByRole('button', { name: 'Ручная рамка' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Автоматически' }))
    fireEvent.click(screen.getByRole('button', { name: 'Пропорция 9:16' }))
    fireEvent.click(screen.getByRole('button', { name: 'По центру 9:16' }))
    fireEvent.click(screen.getByRole('button', { name: 'Перерендерить клип' }))
    expect(onModeChange).toHaveBeenCalledWith('auto')
    expect(onLockChange).toHaveBeenCalledWith(false)
    expect(onCenter).toHaveBeenCalledOnce()
    expect(onRerender).toHaveBeenCalledOnce()

    rerender(<FramePanel {...props} busy status={{ text: 'Рендер кадрирования…', kind: 'busy' }} />)
    expect(screen.getByRole('button', { name: 'Кадрирую…' })).toBeDisabled()
    expect(screen.getByText('Рендер кадрирования…')).toHaveClass('clip__framing-status', 'is-busy')
  })

  it('moves and resizes the controlled crop using normalized drag deltas', () => {
    const onCropChange = vi.fn()
    const { container } = render(<FramePanel {...props} onCropChange={onCropChange} />)
    const cropContainer = container.querySelector('.clip__crop-container')!
    cropContainer.getBoundingClientRect = () => ({ x: 0, y: 0, left: 0, top: 0, right: 160, bottom: 90, width: 160, height: 90, toJSON: () => ({}) })

    fireEvent.pointerDown(container.querySelector('.clip__crop-box')!, { pointerId: 7, clientX: 10, clientY: 10 })
    fireEvent.pointerMove(container.querySelector('.clip__framing')!, { pointerId: 7, clientX: 26, clientY: 19 })
    expect(onCropChange).toHaveBeenLastCalledWith({ x: 0.35, y: 0, width: 0.5, height: 1 })
    fireEvent.pointerUp(container.querySelector('.clip__framing')!, { pointerId: 7 })

    onCropChange.mockClear()
    fireEvent.pointerDown(container.querySelector('[data-handle="e"]')!, { pointerId: 8, clientX: 0, clientY: 0 })
    fireEvent.pointerMove(container.querySelector('.clip__framing')!, { pointerId: 8, clientX: 16, clientY: 0 })
    const resized = onCropChange.mock.lastCall?.[0]
    expect(resized.width / resized.height).toBeCloseTo((9 / 16) / (160 / 90))
    expect(resized.x).toBe(0.25)
    expect(resized.y).toBe(0)
  })

  it('scrubs the clean source video and formats the current timestamp', () => {
    const { container } = render(<FramePanel {...props} />)
    const video = container.querySelector('video')!
    Object.defineProperty(video, 'duration', { configurable: true, value: 125 })
    fireEvent.change(screen.getByRole('slider', { name: 'Кадр' }), { target: { value: '50' } })
    expect(video.currentTime).toBe(62.5)
    expect(container.querySelector('.clip__crop-time')).toHaveTextContent('01:02')
  })
})
