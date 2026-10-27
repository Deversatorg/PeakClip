import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import VersionStrip from './VersionStrip'
import type { ClipVersion } from './VersionStrip'

const versions: ClipVersion[] = [
  { version_id: 'original', kind: 'original', created_at: '2026-10-24T09:05:00' },
  { version_id: 'v2', n: 2, kind: 'burn', music: true, title_off: true, created_at: '2026-10-24T10:06:00' },
]

describe('VersionStrip', () => {
  afterEach(() => {
    vi.clearAllMocks()
    delete (window as Window & { translations?: Record<string, Record<string, string>> }).translations
  })

  it('preserves the version pills, accessible labels, and switch callback', () => {
    const onSwitch = vi.fn()
    const { container } = render(<VersionStrip domKey="clip-a" versions={versions} activeVersion="original" onSwitch={onSwitch} />)

    expect(container.querySelector('.clip__vers')).not.toHaveAttribute('hidden')
    expect(container.querySelector('.clip__vers-list')).toHaveAttribute('aria-labelledby', 'clipvers-clip-a')
    expect(screen.getByRole('button', { name: /Исходник.*без правок/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: /Исходник.*без правок/ })).not.toBeDisabled()
    expect(screen.getByRole('button', { name: /Версия 1.*музыка, без заголовка/ })).toHaveAttribute('title')
    expect(container.querySelectorAll('.clip__ver-tag')).toHaveLength(3)

    fireEvent.click(screen.getByRole('button', { name: /Версия 1/ }))
    expect(onSwitch).toHaveBeenCalledWith('v2')
  })

  it('hides when there is no choice and represents busy and error states accessibly', () => {
    const { container, rerender } = render(<VersionStrip versions={[versions[0]!]} activeVersion="original" onSwitch={vi.fn()} />)
    expect(container.querySelector('.clip__vers')).toHaveAttribute('hidden')

    rerender(<VersionStrip versions={versions} activeVersion="original" busy status="Переключаю…" onSwitch={vi.fn()} />)
    expect(container.querySelector('.clip__vers-status')).toHaveClass('is-busy')
    expect(container.querySelector('.clip__vers-status .vh')).toHaveTextContent('Переключаю…')
    expect(screen.getByRole('button', { name: /Версия 1/ })).toBeDisabled()

    rerender(<VersionStrip versions={versions} activeVersion="original" error="Не удалось переключить" onSwitch={vi.fn()} />)
    expect(screen.getByRole('alert')).toHaveClass('is-error')
    expect(screen.getByRole('alert')).toHaveTextContent('Не удалось переключить')
  })
})
