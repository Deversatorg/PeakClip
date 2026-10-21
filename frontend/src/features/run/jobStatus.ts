import type { JobStatusValue } from '../../shared/api/jobTypes'

export type JobPhase = 'active' | 'terminal' | 'unknown'

/** Неизвестный статус не является успешным или окончательным ответом. */
export function jobPhase(status: unknown): JobPhase {
  if (status === 'queued' || status === 'running' || status === 'publishing') return 'active'
  if (status === 'done' || status === 'error' || status === 'cancelled') return 'terminal'
  return 'unknown'
}

/** Используется будущим наблюдателем при наличии jobId; unknown продолжает ожидание. */
export function shouldWatchJob(status: unknown): boolean {
  return jobPhase(status) !== 'terminal'
}

/** У неизвестного статуса опрос продолжается, но действие отмены недоступно. */
export function canCancelJob(status: unknown): boolean {
  return jobPhase(status) === 'active'
}

export function isTerminalJob(status: unknown): status is Extract<JobStatusValue, 'done' | 'error' | 'cancelled'> {
  return jobPhase(status) === 'terminal'
}
