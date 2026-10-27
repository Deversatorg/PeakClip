import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import FootageSelection from './FootageSelection'

const pick = {
  id: 'clip/a b', title: 'Rainy street', position: 'top', media_type: 'video',
  duration: 12.8, hasAudio: true, share: 0.45, scale: 1.2, focus: 0.5,
  start: 3, volume: 0.65,
}
const callbacks = () => ({ onPosition: vi.fn(), onValue: vi.fn(), onRemove: vi.fn() })

describe('FootageSelection', () => {
  it('renders the selected footage, translated controls, and formatted outputs', () => {
    const { container } = render(<FootageSelection pick={pick} status={{ kind: 'info', text: 'Ready' }} {...callbacks()} />)
    expect(container.querySelector('.clip__foot-pick')).toBeVisible()
    expect(container.querySelector('.clip__foot-pick-name')).toHaveTextContent('Rainy street')
    expect(container.querySelector('.clip__foot-pick-thumb')).toHaveAttribute('src', '/api/footage/clip%2Fa%20b/thumb')
    expect(container.querySelector('[data-position="top"]')).toHaveAttribute('aria-pressed', 'true')
    expect(container.querySelector('[data-position="top"]')).toHaveClass('is-active')
    expect(container.querySelector('[data-foot-out="share"]')).toHaveTextContent('45%')
    expect(container.querySelector('[data-foot-out="scale"]')).toHaveTextContent('120%')
    expect(container.querySelector('[data-foot-out="focus"]')).toHaveTextContent('центр')
    expect(container.querySelector('[data-foot-out="start"]')).toHaveTextContent('0:03')
    expect(container.querySelector('[data-foot-out="volume"]')).toHaveTextContent('65%')
    expect(container.querySelector('.clip__foot-status')).toHaveClass('is-info')
    expect(screen.getByText('Ready')).toBeInTheDocument()
  })

  it('keeps sliders controlled and reports position, value, and remove actions', () => {
    const handlers = callbacks()
    const { container } = render(<FootageSelection pick={pick} {...handlers} />)
    const start = container.querySelector('[data-foot="start"]') as HTMLInputElement
    expect(start).toHaveValue('3')
    expect(start).toHaveAttribute('min', '0')
    expect(start).toHaveAttribute('max', '11')
    expect(start).toHaveAttribute('step', '0.5')
    fireEvent.click(container.querySelector('[data-position="bottom"]')!)
    expect(handlers.onPosition).toHaveBeenCalledWith('bottom')
    fireEvent.change(container.querySelector('[data-foot="share"]')!, { target: { value: '0.52' } })
    expect(handlers.onValue).toHaveBeenCalledWith('share', 0.52)
    fireEvent.click(screen.getByRole('button', { name: 'Убрать вставку' }))
    expect(handlers.onRemove).toHaveBeenCalledOnce()
  })

  it('disables image start and audio controls and shows the image output', () => {
    const image = { ...pick, media_type: 'image', hasAudio: true, start: 0, volume: 0 }
    const { container, rerender } = render(<FootageSelection pick={image} {...callbacks()} />)
    expect(container.querySelector('[data-foot="start"]')).toBeDisabled()
    expect(container.querySelector('[data-foot="volume"]')).toBeDisabled()
    expect(container.querySelector('[data-foot-out="start"]')).toHaveTextContent('—')
    expect(container.querySelector('[data-foot-out="volume"]')).toHaveTextContent('нет звука')

    rerender(<FootageSelection pick={{ ...pick, hasAudio: false }} {...callbacks()} />)
    expect(container.querySelector('[data-foot="start"]')).toBeEnabled()
    expect(container.querySelector('[data-foot="volume"]')).toBeDisabled()
    expect(container.querySelector('[data-foot-out="volume"]')).toHaveTextContent('нет звука')
  })

  it('hides the selected footage box when no pick exists', () => {
    const { container } = render(<FootageSelection pick={null} status={null} {...callbacks()} />)
    expect(container.querySelector('.clip__foot-pick')).not.toBeVisible()
  })
})
