import type { StartReply } from '../../shared/api/jobs'

export type FailureDecision =
  | { action: 'signin' | 'resume' }
  | { action: 'show'; key: string; fallback?: string; detail?: string;
      retryAfter?: number; resend?: boolean; quota?: boolean }

/** One decision table for the old form and the new form's future start flow. */
const CODE_TEXT: Record<string, { key: string; fallback: string }> = {
  pilot_paused: { key: 'js_pilot_paused', fallback: 'Новые задачи временно приостановлены. Готовые клипы и история доступны.' },
  disk_space_low: { key: 'js_disk_space_low', fallback: 'На сервере мало свободного места. Новые задачи временно недоступны. Повторите позже.' },
  // P ccb026e: отказ очереди при запуске говорит теми же словами, что и при перерисовке.
  queue_full: { key: 'js_render_queue_full', fallback: 'Очередь обработки клипов заполнена. Повторите через несколько минут.' },
  queue_unavailable: { key: 'js_render_queue_unavailable', fallback: 'Очередь обработки клипов временно недоступна. Повторите позже.' },
  storage_exhausted: { key: 'js_start_storage_exhausted', fallback: 'Не хватает места для новых клипов.' },
  source_window_empty: { key: 'js_start_source_window_empty', fallback: 'Пропуски начала и конца не оставляют времени для клипов. Уменьшите их.' },
  email_not_verified: { key: 'auth_err_unverified', fallback: 'Сначала подтвердите адрес почты.' },
}

export function startFailure(reply: StartReply): FailureDecision {
  if (reply.kind === 'signin') return { action: 'signin' }
  if (reply.kind === 'lost') return {
    action: 'show', key: reply.reason === 'body' ? 'err_start' : 'err_offline',
  }
  if (reply.kind === 'accepted') throw new Error('Принятый запуск не является отказом')
  if (reply.status === 401) return { action: 'signin' }
  if (reply.status === 409) return { action: 'resume' }
  const code = reply.code || (typeof reply.detail === 'string' ? reply.detail : null)
  const known = code && Object.hasOwn(CODE_TEXT, code) ? CODE_TEXT[code] : undefined
  if (known) return { action: 'show', ...known, resend: code === 'email_not_verified' }
  if (reply.status === 402) return { action: 'show', key: 'quota_err_generic', quota: true }
  if (reply.status === 422) return { action: 'show', key: 'js_start_invalid_body',
    fallback: 'Сервер не принял параметры. Проверьте поля и попробуйте снова.' }
  if (reply.status === 429 && reply.retryAfter !== null)
    return { action: 'show', key: 'js_start_retry_after',
      fallback: 'Слишком часто. Повторите через {seconds} с.', retryAfter: reply.retryAfter }
  if (typeof reply.detail === 'string') return { action: 'show', key: '', detail: reply.detail }
  return { action: 'show', key: 'err_start' }
}
