import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import RunActions from './RunActions'

describe('RunActions', () => {
  it('allows one click only while ready and exposes a refusal beside the button', () => {
    const launch = vi.fn()
    const { rerender } = render(<RunActions ready sending={false} onLaunch={launch} quotaHint="Осталось 10 минут" />)
    fireEvent.click(screen.getByRole('button', { name: 'Нарезать стрим' }))
    expect(launch).toHaveBeenCalledOnce()
    expect(document.getElementById('quotaLine')).toHaveTextContent('Осталось 10 минут')
    rerender(<RunActions ready sending onLaunch={launch} error="Нет связи" />)
    expect(document.getElementById('startBtn')).toBeDisabled()
    expect(screen.getByRole('alert')).toHaveTextContent('Нет связи')
    rerender(<RunActions ready={false} sending={false} onLaunch={launch} />)
    expect(document.getElementById('startBtn')).toBeDisabled()
  })
})
