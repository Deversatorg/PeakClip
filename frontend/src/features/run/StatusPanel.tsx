import { useEffect, useMemo, useState } from 'react'
import { useI18n } from '../../useI18n'
import { barUpdate, creepValue, humanElapsed, progressCells, publicationProgress, stepClass, stepState,
  PUBLICATION_STAGE_SPAN, STAGE_ORDER } from './progress'
import { canCancelJob } from './jobStatus'
import type { RunState } from './runStore'
import type { WatchEvent } from './jobWatch'

export type RunNote = 'live' | 'resumed' | 'conflict' | 'finished'

export interface StatusPanelProps {
  state: RunState
  note?: RunNote | null
  watchEvent?: Extract<WatchEvent, { kind: 'offline' | 'signin' | 'gone' }> | null
  cancelling?: boolean
  onCancel?: () => void
  onResendEmail?: () => void
  resendEmail?: boolean
  logs?: string[]
  cancelError?: string | null
}

const statusLabels: Record<string, [string, string]> = {
  queued: ['Задача в очереди', 'Queued'],
  running: ['Обработка…', 'Processing…'],
  publishing: ['Публикация клипов…', 'Publishing clips…'],
  done: ['Готово', 'Done'],
  error: ['Ошибка', 'Error'],
  cancelled: ['Отменено', 'Cancelled'],
}

const stepKeys: Record<string, string> = {
  resolving: 'step_info', scanning: 'step_scan', scoring: 'step_score',
  refining: 'step_refine', moments: 'step_refine', cutting: 'step_cut', done: 'step_done',
  publishing: 'status_publishing',
}
const statusSteps = [...STAGE_ORDER.slice(0, -1), 'publishing', 'done']

/** W01: во время публикации все шаги до неё пройдены, итог ещё впереди. Общая
 * STAGE_ORDER старой формы публикации не знает, поэтому шаг решается здесь. */
function publishingStep(status: string | null, step: string): 'active' | 'done' | null | undefined {
  if (status !== 'publishing') return step === 'publishing' ? null : undefined
  return step === 'publishing' ? 'active' : step === 'done' ? null : 'done'
}

function noteTime(value: string | null, locale: string): string {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' })
}

export function StatusPanel({ state, note, watchEvent, cancelling = false, onCancel,
  onResendEmail, resendEmail = false, logs, cancelError }: StatusPanelProps) {
  const { t, lang } = useI18n()
  const [logOpen, setLogOpen] = useState(false)
  const [now, setNow] = useState(() => Date.now())
  const [shownPercent, setShownPercent] = useState(0)
  useEffect(() => {
    if (!state.active) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [state.active])
  const snapshot = state.snapshot
  const progress = publicationProgress(state.status, snapshot?.progress ?? {})
  const reported = state.status === 'publishing' ? progress.percent : state.percent ?? progress.percent
  const realPercent = Math.min(100, Math.max(0, reported ?? 0))
  const target = barUpdate(progress, Math.max(shownPercent, realPercent), PUBLICATION_STAGE_SPAN).target
  useEffect(() => {
    if (!state.active || target <= realPercent) return
    const timer = window.setInterval(() => setShownPercent(previous => {
      const base = Math.max(previous, realPercent)
      return creepValue(base, target) ?? base
    }), 1000)
    return () => window.clearInterval(timer)
  }, [state.active, realPercent, target])
  const stage = state.status === 'publishing' ? 'publishing' : (progress.stage ?? state.status)
  const lastLive = useMemo(() => stage === 'error' ? 'cutting' : stage, [stage])
  const displayStage = stepState(stage, lastLive).stage
  const percent = state.active ? Math.max(realPercent, shownPercent) : realPercent
  const label = statusLabels[state.status || '']
  const title = label ? t(`status_${state.status}`, lang === 'ru' ? label[0] : label[1]) : (state.status || '—')
  const cells = progressCells(progress, key => t(key, key), () => lang)
  const logLines = logs ?? snapshot?.log_lines ?? []
  const noteKey = note ? `run_note_${note}` : null
  const noteFallback: Record<RunNote, string> = {
    live: 'Можно закрыть вкладку: обработка продолжится на сервере, а клипы появятся в {history}.',
    resumed: 'Вы вернулись к обработке, начатой в {time}. Она продолжается на сервере, а клипы появятся в {history}.',
    conflict: 'У вас уже идёт обработка. Новую можно запустить, когда эта закончится. Клипы появятся в {history}.',
    finished: 'Обработка закончилась, пока вас не было. Её клипы есть в {history}.',
  }
  const noteText = noteKey ? t(noteKey, noteFallback[note!])
    .replace('{time}', noteTime(state.startedAt, lang)).replace('{history}', t('run_note_history', lang === 'ru' ? 'истории' : 'history')) : ''
  const noteParts = noteText.split(t('run_note_history', lang === 'ru' ? 'истории' : 'history'))

  const panelClass = `panel status-panel${state.active ? ' is-live' : ''}${state.status === 'error' ? ' is-failed' : ''}`
  return <section className={panelClass} id="status-section" aria-live="polite" aria-label={t('panel_status', 'Статус')}>
    <div className="panel__head">
      <h2 className="panel__title">{t('panel_status', 'Статус')}</h2>
      {canCancelJob(state.status) && onCancel && <button type="button" className="btn btn--sm btn--ghost"
        disabled={cancelling} onClick={onCancel}>{cancelling ? t('status_cancelling', 'Останавливаю…') : t('btn_cancel', 'Остановить')}</button>}
    </div>

    {watchEvent?.kind === 'offline' && <p className="run-error" role="status">{t('err_poll_offline', 'Нет связи с сервером. Обработка продолжается там — переподключаюсь…')}</p>}
    {watchEvent?.kind === 'signin' && <p className="run-error" role="status">{t('err_poll_signin', 'Сессия закончилась. Войдите снова — обработка продолжается на сервере.')}</p>}
    {watchEvent?.kind === 'gone' && <p className="run-error" role="alert">{t('err_poll_gone', 'Задача больше не найдена на сервере.')}</p>}
    {cancelError && <p className="run-error" role="alert">{cancelError}</p>}
    {resendEmail && <div className="run-error" role="alert">
      <span>{t('email_not_verified', 'Подтвердите адрес электронной почты, чтобы продолжить.')}</span>
      {onResendEmail && <button type="button" className="btn btn--sm" onClick={onResendEmail}>{t('auth_resend', 'Отправить письмо ещё раз')}</button>}
    </div>}

    <div className="stage-row">
      <span className="stage-name" data-status={state.status || 'idle'}>{title}</span>
      <span className="stage-meta" aria-hidden="true">
        <span className="stage-time">{state.startedAt ? humanElapsed(now - new Date(state.startedAt).getTime()) : '0:00'}</span>
        <span className="stage-pct">{Math.floor(percent)}%</span>
      </span>
    </div>
    {state.status === 'error' && <p className="run-error" role="alert">
      {t('err_failed', 'Ошибка выполнения: ')}{snapshot?.error_code === 'queue_lost'
        ? t('err_queue_lost', 'Очередь потеряла ожидавшую задачу. Минуты записи не списаны. Запустите её снова.')
        : snapshot?.error || t('err_unknown', 'Неизвестная ошибка')}
    </p>}
    {state.status === 'cancelled' && <p className="run-note" role="status">
      {t('msg_cancelled', 'Задача отменена')}
    </p>}
      <div className="bar" role="progressbar" aria-label={t('panel_status', 'Прогресс')}
      aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.floor(percent)}>
      <div id="barFill" style={{ '--fill': String(percent / 100) } as React.CSSProperties} />
    </div>
    {progress.label && <p className="stage-detail">{progress.label}</p>}

    {note && <p className="run-note" data-kind={note}>{noteParts[0]}<a className="run-note__link" href="/profile?tab=history">{t('run_note_history', lang === 'ru' ? 'истории' : 'history')}</a>{noteParts.slice(1).join(t('run_note_history', lang === 'ru' ? 'истории' : 'history'))}</p>}

    <ul className="steps" id="steps">
      {statusSteps.map(step => <li key={step} data-stage={step} className={publishingStep(state.status, step)
        ?? stepClass(displayStage, step) ?? undefined}>
        <span>{t(stepKeys[step] || step, step)}</span>
      </li>)}
    </ul>
    {cells.length > 0 && <div className="stats">{cells.map(([key, value]) => <div className="stat" key={key}><div className="k">{t(key, key)}</div><div className="v">{value}</div></div>)}</div>}

    <div className="reveal">
      <button type="button" className="reveal__tab" aria-expanded={logOpen} aria-controls="run-log"
        onClick={event => { event.stopPropagation(); setLogOpen(open => !open) }}>{t('summary_log', 'Журнал работы')}</button>
      {logOpen && <div className="reveal__pane" id="run-log" role="region"><pre id="log">{logLines.join('\n')}</pre></div>}
    </div>
  </section>
}
