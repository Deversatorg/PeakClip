import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_FORM, type RunFormState } from './formModel'
import { PlatformContext } from './platformContext'
import { PlatformStore } from './platformStore'
import SourceCard, { ModeSelector } from './SourceCard'

function renderCard(state: RunFormState = DEFAULT_FORM, onChange = vi.fn(), onSubmit = vi.fn()) {
  const store = new PlatformStore(null, null)
  return { ...render(<PlatformContext.Provider value={store}>
    <SourceCard state={state} onChange={onChange} onSubmit={onSubmit} />
    <ModeSelector state={state} onChange={onChange} />
  </PlatformContext.Provider>), onChange, onSubmit, store }
}

describe('SourceCard', () => {
  it.each(['twitch', 'kick'] as const)('offers live when enabled on %s and asks for a channel', platform => {
    const state = { ...DEFAULT_FORM, platform }
    const change = vi.fn()
    const view = render(<ModeSelector state={state} onChange={change} />)
    expect(screen.queryByText('Лайв')).toBeNull()
    view.rerender(<ModeSelector state={state} onChange={change} liveEnabled />)
    fireEvent.click(screen.getByText('Лайв'))
    expect(change).toHaveBeenCalledWith({ mode: 'stream' })
    view.unmount()
    renderCard({ ...state, mode: 'stream' })
    expect(screen.getByLabelText('Ссылка на канал')).toBeInTheDocument()
  })

  it('shows the platform gate until a controlled platform is selected', () => {
    const { onChange, store } = renderCard()
    expect(screen.getByText('Выбери платформу выше, чтобы настроить нарезку.')).toBeInTheDocument()
    fireEvent.click(screen.getByLabelText(/Kick/))
    expect(onChange).toHaveBeenCalledWith({ platform: 'kick' })
    expect(store.getSnapshot()).toBe('kick')
  })

  it('controls URL, platform modes, and sequential start time', () => {
    const onChange = vi.fn()
    const state = { ...DEFAULT_FORM, platform: 'youtube' as const, url: 'https://youtu.be/example', mode: 'sequential' as const }
    const { onSubmit } = renderCard(state, onChange)
    expect(screen.getByLabelText('Ссылка на YouTube')).toHaveValue(state.url)
    fireEvent.change(screen.getByLabelText('Ссылка на YouTube'), { target: { value: 'https://youtu.be/next' } })
    expect(onChange).toHaveBeenCalledWith({ url: 'https://youtu.be/next' })
    expect(screen.getByLabelText('Старт')).toHaveValue('00:00:00')
    fireEvent.change(screen.getByLabelText('Старт'), { target: { value: '00:12:34' } })
    expect(onChange).toHaveBeenCalledWith({ seqStartText: '00:12:34' })
    fireEvent.keyDown(screen.getByLabelText('Ссылка на YouTube'), { key: 'Enter' })
    expect(onSubmit).toHaveBeenCalledOnce()
  })

  it('offers the ready Twitch clip mode only on Twitch', () => {
    const twitch = { ...DEFAULT_FORM, platform: 'twitch' as const }
    const { rerender } = renderCard(twitch)
    expect(screen.getByText('Готовый клип').closest('label')).toBeInTheDocument()
    rerender(<PlatformContext.Provider value={new PlatformStore(null, null)}>
      <SourceCard state={{ ...DEFAULT_FORM, platform: 'kick' }} onChange={vi.fn()} />
      <ModeSelector state={{ ...DEFAULT_FORM, platform: 'kick' }} onChange={vi.fn()} />
    </PlatformContext.Provider>)
    expect(screen.queryByText('Готовый клип')).not.toBeInTheDocument()
  })
})
