import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ColorPanel from './ColorPanel'

const values = { brightness: 0.12, contrast: 1.25, saturation: 1.5, gamma: 0.9 }
const bounds = {
  brightness: { min: -0.3, max: 0.4 },
  contrast: { min: 0.6, max: 1.8 },
  saturation: { min: 0.1, max: 2.5 },
  gamma: { min: 0.7, max: 1.4 },
}

describe('ColorPanel', () => {
  afterEach(() => {
    vi.clearAllMocks()
    delete (window as Window & { translations?: Record<string, Record<string, string>> }).translations
  })

  it('renders controlled values and supplied bounds, and reports edits and reset', () => {
    const onChange = vi.fn()
    const onReset = vi.fn()
    const { container } = render(<ColorPanel domKey="clip-a" values={values} bounds={bounds} onChange={onChange} onReset={onReset} />)

    expect(container.querySelector('.clip__color')).toHaveAttribute('data-clip-id', 'clip-a')
    expect(container.querySelector('[data-color-out="brightness"]')).toHaveTextContent('+0.12')
    expect(container.querySelector('[data-color-out="contrast"]')).toHaveTextContent('×1.25')
    expect(container.querySelector('[data-grade="brightness"]')).toHaveAttribute('min', '-0.3')
    expect(container.querySelector('[data-grade="brightness"]')).toHaveAttribute('max', '0.4')
    expect(container.querySelector('[data-grade="gamma"]')).toHaveValue('0.9')

    fireEvent.change(container.querySelector('[data-grade="saturation"]')!, { target: { value: '2.1' } })
    expect(onChange).toHaveBeenCalledWith('saturation', 2.1)
    fireEvent.click(screen.getByRole('button', { name: 'Сбросить цветокор' }))
    expect(onReset).toHaveBeenCalledOnce()
  })
})
