import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import ParamsCard from './ParamsCard'
import { DEFAULT_FORM, type RunFormState } from './formModel'

function Harness({ initial = DEFAULT_FORM, onPatch = vi.fn() }: { initial?: RunFormState; onPatch?: (patch: Partial<RunFormState>) => void }) {
  const [state, setState] = useState(initial)
  return <ParamsCard state={state} onChange={patch => { onPatch(patch); setState(current => ({ ...current, ...patch })) }} />
}

describe('ParamsCard', () => {
  it('renders controlled parameter defaults and optional source credit', () => {
    render(<Harness />)
    expect(screen.getByLabelText('Клипов за прогон')).toHaveValue(5)
    expect(screen.getByLabelText('Максимум на клип')).toHaveValue(45)
    expect(screen.queryByLabelText('Пул кандидатов')).not.toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /Указать автора/ })).not.toBeChecked()
    expect(screen.getByRole('radio', { name: /Автоматически/ })).toBeChecked()
  })

  it('reveals appearance choices progressively after a selection', () => {
    render(<Harness />)
    expect(document.getElementById('qualityGroup')).toHaveClass('hidden')
    expect(document.getElementById('formatGroup')).toHaveClass('hidden')
    fireEvent.click(screen.getByRole('radio', { name: /720p/ }))
    expect(document.getElementById('qualityGroup')).not.toHaveClass('hidden')
    expect(document.getElementById('formatGroup')).toHaveClass('hidden')
    fireEvent.click(screen.getByRole('radio', { name: /Высокая/ }))
    expect(document.getElementById('formatGroup')).not.toHaveClass('hidden')
  })

  it('applies a preset and expands its appearance controls', () => {
    const onPatch = vi.fn()
    render(<Harness onPatch={onPatch} />)
    fireEvent.click(screen.getByRole('button', { name: /Шортсы/ }))
    expect(onPatch).toHaveBeenCalledWith(expect.objectContaining({ top: 3, maxDuration: 45, vertical: 'blur', cutQuality: 'deep' }))
    expect(screen.getByLabelText('Клипов за прогон')).toHaveValue(3)
    expect(screen.getByLabelText('Максимум на клип')).toHaveValue(45)
    expect(screen.getByRole('radio', { name: /Размытые поля/ })).toBeChecked()
    expect(document.getElementById('qualityGroup')).not.toHaveClass('hidden')
    expect(document.getElementById('formatGroup')).not.toHaveClass('hidden')
  })

  it('hides scan-only controls for YouTube clips and keeps numeric values controlled', () => {
    const initial = { ...DEFAULT_FORM, platform: 'youtube' as const, mode: 'clip' as const }
    const onPatch = vi.fn()
    render(<Harness initial={initial} onPatch={onPatch} />)
    expect(screen.queryByLabelText('Пул кандидатов')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Клипов за прогон'), { target: { value: '8' } })
    expect(onPatch).toHaveBeenCalledWith({ top: 8 })
    expect(screen.getByLabelText('Клипов за прогон')).toHaveValue(8)
  })
})
