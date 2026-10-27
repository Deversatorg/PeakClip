import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TitlePanel from './TitlePanel'

const values = {
  colour: '#ffffff', size: 1, outline: 2, shadow: 3,
  plate: false, plate_colour: '#000000', plate_alpha: 0.5,
  plate_radius: 8, mode: 'intro', position: 'center', duration: 3,
}
const noop = () => undefined
const props = {
  domKey: 'clip-1', values,
  bounds: { size: { min: 0.7, max: 1.5 }, outline: { min: 1, max: 12 }, shadow: { min: 0, max: 10 }, plate_radius: { min: 0, max: 32 } },
  durationBounds: { min: 0.5, max: 5 }, presets: [] as Array<{ id: string; name: string; values: { colour: string } }>,
  onChange: noop, onReturn: noop, onReset: noop, onPresetApply: noop, onPresetDelete: noop, onPresetSave: noop,
}

describe('TitlePanel', () => {
  afterEach(() => {
    delete (window as Window & { translations?: Record<string, Record<string, string>> }).translations
  })

  it('emits controlled knob, mode, and position changes with server bounds', () => {
    const onChange = vi.fn()
    const { container } = render(<TitlePanel {...props} onChange={onChange} />)

    expect(container.querySelector('[data-knob="size"]')).toHaveAttribute('min', '0.7')
    expect(container.querySelector('[data-knob="size"]')).toHaveAttribute('max', '1.5')
    fireEvent.change(container.querySelector('[data-knob="size"]')!, { target: { value: '1.25' } })
    expect(onChange).toHaveBeenLastCalledWith({ kind: 'knob', name: 'size', value: 1.25 })
    fireEvent.click(container.querySelector('[data-knob="plate"]')!)
    expect(onChange).toHaveBeenLastCalledWith({ kind: 'knob', name: 'plate', value: true })
    fireEvent.click(screen.getByRole('button', { name: 'Постоянный' }))
    expect(onChange).toHaveBeenLastCalledWith({ kind: 'mode', value: 'static' })
    fireEvent.click(container.querySelector('[data-pos="top"]')!)
    expect(onChange).toHaveBeenLastCalledWith({ kind: 'position', value: 'top' })
  })

  it('disables title controls when off and duration in static mode', () => {
    const { container, rerender } = render(<TitlePanel {...props} values={{ ...values, mode: 'static' }} />)
    expect(container.querySelector('[data-knob="duration"]')).toBeDisabled()
    rerender(<TitlePanel {...props} off />)
    expect(container.querySelector('.clip__style')).toHaveClass('is-title-off')
    expect(screen.getByRole('status')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Вернуть' })).toBeEnabled()
    expect(Array.from(container.querySelectorAll('fieldset')).every(fieldset => fieldset.disabled)).toBe(true)
  })

  it('wires reset, return, preset apply, delete, and save actions', () => {
    const onReturn = vi.fn()
    const onReset = vi.fn()
    const onPresetApply = vi.fn()
    const onPresetDelete = vi.fn()
    const onPresetSave = vi.fn()
    const { rerender } = render(<TitlePanel
      {...props}
      off
      presets={[{ id: 'warm', name: 'Warm', values: { colour: '#aabbcc' } }]}
      onReturn={onReturn}
      onReset={onReset}
      onPresetApply={onPresetApply}
      onPresetDelete={onPresetDelete}
      onPresetSave={onPresetSave}
    />)
    fireEvent.click(screen.getByRole('button', { name: 'Вернуть' }))
    rerender(<TitlePanel
      {...props}
      presets={[{ id: 'warm', name: 'Warm', values: { colour: '#aabbcc' } }]}
      onReturn={onReturn}
      onReset={onReset}
      onPresetApply={onPresetApply}
      onPresetDelete={onPresetDelete}
      onPresetSave={onPresetSave}
    />)
    fireEvent.click(screen.getByRole('button', { name: 'Вернуть как в профиле' }))
    fireEvent.click(screen.getByRole('button', { name: 'Warm' }))
    fireEvent.click(screen.getByRole('button', { name: 'Удалить пресет Warm' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Название пресета' }), { target: { value: 'Мой стиль' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить как пресет' }))
    expect(screen.getByRole('textbox', { name: 'Название пресета' })).toHaveValue('')
    expect(onReturn).toHaveBeenCalledOnce()
    expect(onReset).toHaveBeenCalledOnce()
    expect(onPresetApply).toHaveBeenCalledWith('warm')
    expect(onPresetDelete).toHaveBeenCalledWith('warm')
    expect(onPresetSave).toHaveBeenCalledWith('Мой стиль')
  })
})
