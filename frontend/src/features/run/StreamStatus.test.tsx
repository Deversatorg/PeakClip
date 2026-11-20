import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { JobStatus } from '../../shared/api/jobTypes'
import { emptyRunState } from './runStore'
import { StreamStatus } from './StreamStatus'
import { STREAM_END_LABELS, type StreamProgress } from './streamModel'
import { appendLog } from './useRunController'

function state(status: JobStatus['status'], progress: StreamProgress) {
  return { ...emptyRunState, active: !['done', 'error', 'cancelled'].includes(status),
    jobKind: 'stream' as const, jobId: 'stream-1', status,
    snapshot: { status, job: { kind: 'stream' }, progress } as unknown as JobStatus }
}

it('renders watching telemetry and then finishing without a percent or a second stop', () => {
  const stop = vi.fn()
  const watching = state('running', { stage: 'watching', broadcast_elapsed_s: 5025, messages_per_minute: 16,
    source: 'ok', chat: 'reconnecting', disk_low: true, quality: { height: 720, reason: 'no_eligible_1080p' },
    moments: { found: 3, cutting: 1, ready: 1, skipped: 1 } })
  const view = render(<StreamStatus state={watching} onCancel={stop} />)
  expect(screen.getByText('1:23:45')).toBeInTheDocument()
  expect(screen.getByText('16')).toBeInTheDocument()
  expect(screen.getByText('720p')).toBeInTheDocument()
  expect(screen.getByText(/1080p H.264/)).toBeInTheDocument()
  expect(screen.getByText(/мало места/)).toBeInTheDocument()
  expect(screen.queryByRole('progressbar')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Закончить поиск моментов' }))
  expect(stop).toHaveBeenCalledOnce()
  view.rerender(<StreamStatus state={state('running', { stage: 'finishing' })} onCancel={stop} />)
  expect(screen.getByText('Завершаем клипы')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Закончить поиск моментов' })).toBeDisabled()
})

it.each(Object.entries(STREAM_END_LABELS))('explains end_reason %s', (end_reason, [label]) => {
  render(<StreamStatus state={state('done', { stage: 'done', end_reason })} />)
  expect(screen.getByRole('heading', { name: label })).toBeInTheDocument()
  expect(screen.queryByRole('button')).toBeNull()
})

it('offers archive only when supplied for a successful run', () => {
  const onArchive = vi.fn()
  render(<StreamStatus state={state('done', { stage: 'done', archive: {
    url: 'https://www.twitch.tv/videos/123', broadcast_id: '123', capture_offset_s: null,
  } })} onArchive={onArchive} />)
  fireEvent.click(screen.getByRole('button', { name: 'Нарезать ещё и запись эфира?' }))
  expect(onArchive).toHaveBeenCalledOnce()
})

it('retains only the last 500 log lines', () => {
  const lines = Array.from({ length: 520 }, (_, i) => String(i))
  const merged = appendLog(lines.slice(0, 490), lines.slice(490))
  expect(merged).toEqual(lines.slice(20))
})
