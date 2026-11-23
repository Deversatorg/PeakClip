import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import ParamsCard from './ParamsCard'
import { DEFAULT_FORM, type RunFormState } from './formModel'
import { HealthContext } from './healthContext'
import { HealthStore } from './healthStore'
import { canStartStream } from './streamModel'

function Harness({ initial = DEFAULT_FORM, onPatch = vi.fn() }: { initial?: RunFormState; onPatch?: (patch: Partial<RunFormState>) => void }) {
  const [state, setState] = useState(initial)
  return <ParamsCard state={state} onChange={patch => { onPatch(patch); setState(current => ({ ...current, ...patch })) }} />
}

describe('ParamsCard', () => {
  it.each([
    { enabled: true, role: 'admin', visible: true },
    { enabled: true, role: 'user', visible: false },
    { enabled: true, role: undefined, visible: false },
    { enabled: false, role: 'admin', visible: false },
    { enabled: undefined, role: 'admin', visible: false },
  ])('shows live mode according to the flag ($enabled) and role ($role)', ({ enabled, role, visible }) => {
    render(<ParamsCard state={{ ...DEFAULT_FORM, platform: 'twitch' }} onChange={vi.fn()}
      liveEnabled={canStartStream(enabled, role)} />)
    expect(Boolean(screen.queryByRole('radio', { name: /Лайв/ }))).toBe(visible)
  })

  it('plan limits cap clips and lock resolutions above the plan', () => {
    const view = render(<ParamsCard state={{ ...DEFAULT_FORM, platform: 'twitch' }} onChange={vi.fn()}
      limits={{ maxClips: 3, maxHeight: 720 }} />)
    expect(screen.getByLabelText('Клипов за прогон')).toHaveAttribute('max', '3')
    const full = screen.getByRole('radio', { name: /1080p/ })
    expect(full).toBeDisabled()
    expect(full.closest('label')).toHaveClass('is-locked')
    expect(full.closest('label')).toHaveTextContent('в платном тарифе')
    expect(screen.getByRole('radio', { name: /720p/ })).toBeEnabled()
    view.rerender(<ParamsCard state={{ ...DEFAULT_FORM, platform: 'twitch' }} onChange={vi.fn()} />)
    expect(screen.getByLabelText('Клипов за прогон')).toHaveAttribute('max', '20')
    expect(screen.getByRole('radio', { name: /1080p/ })).toBeEnabled()
  })

  it('renders controlled parameter defaults and optional source credit', () => {
    render(<Harness />)
    expect(screen.getByLabelText('Клипов за прогон')).toHaveValue(5)
    expect(screen.getByLabelText('Максимум на клип')).toHaveValue(45)
    expect(screen.queryByLabelText('Пул кандидатов')).not.toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /Указать автора/ })).not.toBeChecked()
    expect(screen.getByRole('radio', { name: /Автоматически/ })).toBeChecked()
    expect(document.querySelectorAll('#tally i')).toHaveLength(5)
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

  it('hides scan-only controls for YouTube and keeps numeric values controlled', () => {
    const initial = { ...DEFAULT_FORM, platform: 'youtube' as const, mode: 'highlights' as const }
    const onPatch = vi.fn()
    render(<Harness initial={initial} onPatch={onPatch} />)
    expect(screen.queryByLabelText('Пул кандидатов')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Клипов за прогон'), { target: { value: '8' } })
    expect(onPatch).toHaveBeenCalledWith({ top: 8 })
    expect(screen.getByLabelText('Клипов за прогон')).toHaveValue(8)
  })

  it('hides count, duration and chat scan settings for a ready Twitch clip', () => {
    const initial = { ...DEFAULT_FORM, platform: 'twitch' as const, mode: 'clip' as const }
    render(<Harness initial={initial} />)
    expect(screen.queryByLabelText('Клипов за прогон')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Максимум на клип')).not.toBeInTheDocument()
    expect(document.getElementById('whereCard')).not.toBeInTheDocument()
  })

  it('preserves chat delay guidance and stepper controls for Twitch recordings', () => {
    render(<Harness initial={{ ...DEFAULT_FORM, platform: 'twitch' }} />)
    expect(screen.getByLabelText('Пропустить с начала, сек')).toHaveValue(300)
    fireEvent.click(screen.getByText('Тонкая настройка поиска'))
    expect(screen.getByLabelText('Задержка чата')).toHaveAttribute('aria-describedby', 'delayHint')
  })

  it('explains unavailable face tracking and speech recognition from health', async () => {
    const store = new HealthStore(async () => ({ ok: true, status: 200,
      data: { ok: true, pilotPaused: false, faces: false, faces_status: { opencv: true, model: false }, asr: false } }), null)
    await store.load()
    render(<HealthContext.Provider value={store}><Harness /></HealthContext.Provider>)
    expect(document.getElementById('facesWarn')).toHaveTextContent('YuNet')
    expect(document.getElementById('subsWarn')).toHaveTextContent('субтитров не будет')
  })
})
