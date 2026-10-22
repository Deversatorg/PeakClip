import { StrictMode } from 'react'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { PlatformProvider } from './PlatformProvider'
import { usePlatform, useRegisterHeroStageReset } from './usePlatform'
import { PlatformStore } from './platformStore'

function PlatformProbe({ reset = () => {} }: { reset?: () => void }) {
  const { platform, setPlatform } = usePlatform()
  useRegisterHeroStageReset(reset)
  return <>
    <output>{platform}</output>
    <button onClick={() => setPlatform('youtube', true)}>select YouTube</button>
    <input type="radio" name="platform" value="twitch" aria-label="Twitch" />
    <input type="radio" name="platform" value="youtube" aria-label="YouTube" />
  </>
}

describe('PlatformProvider', () => {
  afterEach(() => {
    delete window.setPageSource
    delete window.heroStageReset
    document.body.dataset.src = 'twitch'
  })

  it('keeps the body, React state, legacy alias, and radio selection in sync', async () => {
    const store = new PlatformStore(document, window)
    const view = render(<StrictMode><PlatformProvider store={store}><PlatformProbe /></PlatformProvider></StrictMode>)
    const legacySetter = window.setPageSource
    expect(legacySetter).toBeTypeOf('function')
    expect(document.body.dataset.src).toBe('twitch')

    const onPlatform = vi.fn()
    window.addEventListener('peakclip:platform', onPlatform)
    fireEvent.click(screen.getByRole('button', { name: 'select YouTube' }))
    expect(screen.getByRole('status')).toHaveTextContent('youtube')
    expect(document.body.dataset.src).toBe('youtube')
    expect((screen.getByRole('radio', { name: 'YouTube' }) as HTMLInputElement).checked).toBe(true)
    expect(onPlatform).toHaveBeenCalledTimes(1)

    act(() => legacySetter?.('kick', true))
    expect(screen.getByRole('status')).toHaveTextContent('kick')
    expect(document.body.dataset.src).toBe('kick')
    expect((screen.getByRole('radio', { name: 'Twitch' }) as HTMLInputElement).checked).toBe(false)
    window.removeEventListener('peakclip:platform', onPlatform)
    view.unmount()
  })

  it('updates from the legacy platform event and resets the stage once per change', () => {
    const reset = vi.fn()
    const store = new PlatformStore(document, window)
    render(<PlatformProvider store={store}><PlatformProbe reset={reset} /></PlatformProvider>)

    act(() => window.dispatchEvent(new CustomEvent('peakclip:platform', { detail: { platform: 'kick' } })))
    expect(screen.getByRole('status')).toHaveTextContent('kick')
    expect(document.body.dataset.src).toBe('kick')
    expect(reset).toHaveBeenCalledTimes(1)
    window.heroStageReset?.()
    expect(reset).toHaveBeenCalledTimes(2)
  })
})
