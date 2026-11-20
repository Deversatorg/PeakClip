import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { emptyRunState, type RunState } from '../features/run/runStore'
import ActiveJobNotice from './ActiveJobNotice'

const hooks = vi.hoisted(() => ({
  account: { account: { email: 'a@example.com' } as { email: string } | null, ready: true },
  run: null as unknown as RunState,
  enabled: [] as boolean[],
}))
vi.mock('../useAccount', async importOriginal => ({ ...await importOriginal<object>(), useAccount: () => hooks.account }))
vi.mock('../features/run/useRunStore', () => ({
  useRunStore: (enabled: boolean) => { hooks.enabled.push(enabled); return hooks.run },
}))

const fetchSpy = vi.fn()
beforeEach(() => {
  hooks.account = { account: { email: 'a@example.com' }, ready: true }
  hooks.run = { ...emptyRunState }
  hooks.enabled = []
  vi.stubGlobal('fetch', fetchSpy)
})
afterEach(() => { vi.unstubAllGlobals(); fetchSpy.mockReset() })

const show = () => render(<MemoryRouter><ActiveJobNotice /></MemoryRouter>)

it('reads the shared run store and makes no request of its own', () => {
  hooks.run = { ...emptyRunState, active: true, jobId: 'job-1', status: 'running', percent: 41.7, title: 'Стрим' }
  show()
  expect(screen.getByRole('status')).toHaveTextContent('Идёт обработка · Стрим · 41%')
  expect(screen.getByRole('link', { name: 'Открыть прогресс' })).toHaveAttribute('href', '/#run')
  expect(fetchSpy).not.toHaveBeenCalled()
  expect(hooks.enabled).toContain(true)
})

it('queued shows no percent; publishing stays at 98–99%', () => {
  hooks.run = { ...emptyRunState, active: true, jobId: 'job-1', status: 'queued', percent: 0 }
  const view = show()
  expect(screen.getByRole('status')).toHaveTextContent(/^Задача в очередиОткрыть прогресс$/)
  hooks.run = { ...emptyRunState, active: true, jobId: 'job-1', status: 'publishing', percent: 100 }
  view.rerender(<MemoryRouter><ActiveJobNotice /></MemoryRouter>)
  expect(screen.getByRole('status')).toHaveTextContent('Публикация клипов · 99%')
})

it('a finished run links to history and tells the profile to reload', () => {
  const finished = vi.fn()
  window.addEventListener('peakclip:job-finished', finished)
  try {
    hooks.run = { ...emptyRunState, active: false, ended: 'job-1', status: 'done' }
    show()
    expect(screen.getByRole('status')).toHaveTextContent('Задача завершилась')
    expect(screen.getByRole('link', { name: 'Открыть историю' })).toHaveAttribute('href', '/profile')
    expect(finished).toHaveBeenCalledOnce()
  } finally { window.removeEventListener('peakclip:job-finished', finished) }
})

it('nothing for a guest, before the account is known, or without a run', () => {
  hooks.run = { ...emptyRunState, active: true, jobId: 'job-1', status: 'running' }
  hooks.account = { account: null, ready: true }
  const view = show()
  expect(screen.queryByRole('status')).toBeNull()
  expect(hooks.enabled.every(value => !value)).toBe(true)
  hooks.account = { account: { email: 'a@example.com' }, ready: false }
  view.rerender(<MemoryRouter><ActiveJobNotice /></MemoryRouter>)
  expect(screen.queryByRole('status')).toBeNull()
  hooks.account = { account: { email: 'a@example.com' }, ready: true }
  hooks.run = { ...emptyRunState }
  view.rerender(<MemoryRouter><ActiveJobNotice /></MemoryRouter>)
  expect(screen.queryByRole('status')).toBeNull()
})

it('links a live session directly to its progress without a percent', () => {
  hooks.run = { ...emptyRunState, active: true, jobId: 'live-1', jobKind: 'stream', status: 'running', percent: 37 }
  show()
  expect(screen.getByRole('status')).toHaveTextContent('Идёт лайв-нарезка')
  expect(screen.getByRole('status')).not.toHaveTextContent('37%')
  expect(screen.getByRole('link', { name: 'Открыть прогресс' })).toHaveAttribute('href', '/?streamJob=live-1#status-section')
})
