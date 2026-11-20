import { StrictMode } from 'react'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { RunState } from './runStore'
import { StatusPanel } from './StatusPanel'

function run(status: string, patch: Partial<RunState> = {}): RunState {
  return {
    jobKind: null, active: true, jobId: 'job-1', status, percent: 0, snapshot: null,
    startedAt: null, owner: null, epoch: 1, logFrom: 0, failures: 0, title: null, ended: null,
    ...patch,
  }
}

describe('StatusPanel', () => {
  it.each([
    ['queued'], ['running'], ['publishing'], ['done'], ['error'], ['cancelled'],
  ])('shows the %s state', status => {
    render(<StatusPanel state={run(status)} onCancel={() => undefined} />)
    expect(document.querySelector(`[data-status="${status}"]`)).toBeInTheDocument()
    expect(screen.getByRole('progressbar')).toBeInTheDocument()
    if (status === 'done' || status === 'error' || status === 'cancelled') {
      expect(screen.queryByRole('button', { name: 'Остановить' })).not.toBeInTheDocument()
    } else {
      expect(screen.getByRole('button', { name: 'Остановить' })).toBeInTheDocument()
    }
  })

  it('renders progress, derived stats, and expandable log lines', () => {
    const snapshot = {
      status: 'running', progress: { stage: 'cutting', percent: 73, label: 'Кодирую клип',
        cutting: { current: 2, total: 4, step: 'encode' }, coverage: 80 },
      log_lines: ['first line', 'second line'], log_total: 2,
    } as RunState['snapshot']
    render(<StatusPanel state={run('running', { percent: 73, snapshot })} />)
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '73')
    expect(document.querySelector('#barFill')).toHaveStyle({ '--fill': '0.73' })
    expect(screen.getByText('Кодирую клип')).toBeInTheDocument()
    expect(screen.getByText('2 / 4')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Журнал работы' }))
    expect(document.querySelector('pre')?.textContent).toBe('first line\nsecond line')
  })

  it('shows the server failure and cancellation reason below the status', () => {
    const snapshot = { status: 'error', error: 'Источник недоступен', progress: {},
      log_lines: [], log_total: 0 } as unknown as RunState['snapshot']
    const view = render(<StatusPanel state={run('error', { snapshot })} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Источник недоступен')
    view.rerender(<StatusPanel state={run('cancelled')} />)
    expect(screen.getByRole('status')).toHaveTextContent('Задача отменена')
  })

  it('explains a lost queued job using the server error code', () => {
    const snapshot = { status: 'error', error: 'QueueLost', error_code: 'queue_lost', progress: {},
      log_lines: [], log_total: 0 } as unknown as RunState['snapshot']
    render(<StatusPanel state={run('error', { snapshot })} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Очередь потеряла ожидавшую задачу')
    expect(screen.getByRole('alert')).toHaveTextContent('Минуты записи не списаны')
  })

  it('moves the bar gently toward the current step while the server works', () => {
    vi.useFakeTimers()
    try {
      const snapshot = { status: 'running', progress: { stage: 'scanning', percent: 10 },
        log_lines: [], log_total: 0 } as unknown as RunState['snapshot']
      render(<StatusPanel state={run('running', { percent: 10, snapshot })} />)
      expect(document.querySelector('#barFill')).toHaveStyle({ '--fill': '0.1' })
      act(() => vi.advanceTimersByTime(1000))
      const fill = Number((document.querySelector('#barFill') as HTMLElement).style.getPropertyValue('--fill'))
      expect(fill).toBeGreaterThan(0.1)
      expect(fill).toBeLessThan(0.16)
    } finally {
      vi.useRealTimers()
    }
  })

  it('W01: the last clip creeps toward 98%, leaving the rest to publication', () => {
    vi.useFakeTimers()
    try {
      const snapshot = { status: 'running', progress: { stage: 'cutting', percent: 97,
        cutting: { current: 4, total: 4 } }, log_lines: [], log_total: 0 } as unknown as RunState['snapshot']
      render(<StatusPanel state={run('running', { percent: 97, snapshot })} />)
      act(() => vi.advanceTimersByTime(300_000))
      const fill = Number((document.querySelector('#barFill') as HTMLElement).style.getPropertyValue('--fill'))
      expect(fill).toBeGreaterThan(0.975)
      expect(fill).toBeLessThan(0.98)
    } finally {
      vi.useRealTimers()
    }
  })

  it('cleans up the clock and progress timers after a StrictMode remount', () => {
    vi.useFakeTimers()
    try {
      const snapshot = { status: 'running', progress: { stage: 'scanning', percent: 10 },
        log_lines: [], log_total: 0 } as unknown as RunState['snapshot']
      const view = render(<StrictMode><StatusPanel state={run('running', { percent: 10, snapshot })} /></StrictMode>)
      expect(vi.getTimerCount()).toBe(2)
      view.unmount()
      expect(vi.getTimerCount()).toBe(0)
    } finally { vi.useRealTimers() }
  })

  it.each([
    ['offline', 'Нет связи с сервером'], ['signin', 'Сессия закончилась'], ['gone', 'Задача больше не найдена'],
  ] as const)('shows the %s watcher banner', (kind, text) => {
    const event = kind === 'signin' ? { kind, jobId: 'job-1', first: true }
      : kind === 'offline' ? { kind, jobId: 'job-1', failures: 3 } : { kind, jobId: 'job-1' }
    render(<StatusPanel state={run('running')} watchEvent={event} />)
    expect(screen.getByText(new RegExp(text))).toBeInTheDocument()
  })

  it.each(['live', 'resumed', 'conflict', 'finished'] as const)('shows the %s note with a history link', note => {
    render(<StatusPanel state={run('running', { startedAt: '2026-10-22T09:30:00Z' })} note={note} />)
    expect(screen.getByRole('link', { name: 'истории' })).toHaveAttribute('href', '/profile?tab=history')
    expect(document.querySelector(`[data-kind="${note}"]`)).toBeInTheDocument()
  })

  it('wires cancellation and resend-email actions', () => {
    const cancel = vi.fn(), resend = vi.fn()
    render(<StatusPanel state={run('running')} onCancel={cancel} resendEmail onResendEmail={resend} />)
    fireEvent.click(screen.getByRole('button', { name: 'Остановить' }))
    fireEvent.click(screen.getByRole('button', { name: 'Отправить письмо ещё раз' }))
    expect(cancel).toHaveBeenCalledOnce()
    expect(resend).toHaveBeenCalledOnce()
  })

  it('W01: publication holds the bar at 98–99% and marks the publishing step', () => {
    const snapshot = { status: 'publishing', progress: { stage: 'cutting', percent: 100 },
      log_lines: [], log_total: 0 } as unknown as RunState['snapshot']
    render(<StatusPanel state={run('publishing', { percent: 100, snapshot })} />)
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '99')
    expect(document.querySelector('[data-stage="publishing"]')).toHaveClass('active')
    expect(document.querySelector('[data-stage="cutting"]')).toHaveClass('done')
    expect(document.querySelector('[data-stage="done"]')).not.toHaveClass('done')
  })

  it('W01: a restored publishing job without progress starts at 98%', () => {
    render(<StatusPanel state={run('publishing', { percent: null })} />)
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '98')
  })
})
