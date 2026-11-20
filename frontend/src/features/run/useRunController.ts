import { useCallback, useContext, useEffect, useRef, useState } from 'react'
import { cancelJob, fetchJob } from '../../shared/api/jobs'
import type { ActiveJob } from '../../shared/api/jobTypes'
import { errorText } from '../../components/auth/messages'
import { devHeaders } from '../../quotaForm'
import { useDevMode } from '../../useDevMode'
import { useI18n } from '../../useI18n'
import { runStore } from './runStore'
import { canStart, type RunFormState } from './formModel'
import type { ResultsPort } from '../clip-editor/editorResultChannel'
import { startRun, type LaunchResult } from './startRun'
import { useHealth } from './useHealth'
import { HealthContext } from './healthContext'
import { healthNotice } from './healthNotice'
import { useQuota } from './useQuota'
import { useRunStore } from './useRunStore'
import type { WatchEvent } from './jobWatch'

export const LOG_LIMIT = 500
export const appendLog = (previous: string[], lines: string[]) => [...previous, ...lines].slice(-LOG_LIMIT)

export type RunNote = 'live' | 'resumed' | 'conflict' | 'finished' | null

/** React owns the launch and status UI. RunStore owns discovery and one poller;
 * the page editor provider keeps result delivery until its lazy renderer loads. */
export function useRunController(form: RunFormState, youtubeDuration: number | null, results: ResultsPort) {
  const { t } = useI18n()
  const devMode = useDevMode()
  const health = useHealth()
  const healthStore = useContext(HealthContext)
  const run = useRunStore()
  const quota = useQuota({ platform: form.platform || 'twitch', mode: form.mode, url: form.url,
    ignoreStart: form.ignoreStart, ignoreEnd: form.ignoreEnd,
    sourceDuration: form.platform === 'youtube' ? youtubeDuration : undefined })
  const refreshQuota = quota.refreshQuota
  const [staged, setStaged] = useState<{ available: boolean; allowed: boolean } | null>(null)
  const [sending, setSending] = useState(false)
  const sendingRef = useRef(false)
  const [cancelling, setCancelling] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [resend, setResend] = useState(false)
  const [note, setNote] = useState<RunNote>(null)
  const [watchEvent, setWatchEvent] = useState<WatchEvent | null>(null)
  const [logs, setLogs] = useState<string[]>([])
  const [cancelError, setCancelError] = useState<string | null>(null)
  const watchStop = useRef<(() => void) | null>(null)
  const seenEpoch = useRef(run.epoch)

  const onWatch = useCallback((event: WatchEvent) => {
    if (event.kind === 'snapshot') {
      setWatchEvent(null)
      if (event.data.log_lines?.length) setLogs(previous => appendLog(previous, event.data.log_lines))
      results.snapshot(event.jobId, event.data)
      if (['done', 'error', 'cancelled'].includes(event.data.status)) {
        results.settle(event.jobId, event.data)
        setCancelling(false)
        void refreshQuota()
      }
    } else {
      setWatchEvent(event)
      if (event.kind === 'signin' && event.first)
        window.dispatchEvent(new CustomEvent('peakclip:need-account'))
      if (event.kind === 'gone') setCancelling(false)
    }
  }, [refreshQuota, results])

  const watch = useCallback((jobId: string, startedAt: string | null, kind: RunNote, jobKind: ActiveJob['kind']) => {
    watchStop.current?.()
    watchStop.current = runStore.watch(jobId, startedAt, onWatch, jobKind)
    setNote(kind)
    setWatchEvent(null)
    setCancelling(false)
    setCancelError(null)
    setLogs([])
    void runStore.tick()
  }, [onWatch])

  const restore = useCallback(async (job: ActiveJob, kind: RunNote, current: () => boolean) => {
    if (job.kind === 'extend') {
      if (!job.parent_id) return
      // Extensions keep the launcher locked while the editor displays their parent.
      const parent = await fetchJob(job.parent_id)
      if (!current() || parent.kind !== 'snapshot') return
      results.reset({ platform: parent.data.job?.params?.platform,
        burnSubs: parent.data.job?.params?.burn_subs, vertical: parent.data.job?.params?.vertical })
      setLogs(appendLog([], parent.data.log_lines || []))
      results.snapshot(job.parent_id, parent.data)
      results.settle(job.parent_id, parent.data)
      return
    }
    results.reset({ platform: job.params?.platform, burnSubs: job.params?.burn_subs,
      vertical: job.params?.vertical })
    watch(job.job_id, job.started_at || job.queued_at, kind, job.kind)
  }, [watch, results])

  useEffect(() => {
    let mounted = true
    const epoch = runStore.getSnapshot().epoch
    if (seenEpoch.current !== epoch) {
      seenEpoch.current = epoch
      watchStop.current?.()
      watchStop.current = null
      results.reset()
      setLogs([])
      setNote(null)
      setWatchEvent(null)
      setCancelError(null)
      setError(null)
    }
    void runStore.recover().then(async recovered => {
      if (!mounted || runStore.getSnapshot().epoch !== epoch) return
      const current = () => mounted && runStore.getSnapshot().epoch === epoch
      if (recovered.kind === 'active') {
        await restore(recovered.job, 'resumed', current)
        return
      }
      const linkedStream = new URLSearchParams(window.location.search).get('streamJob')
      const jobId = linkedStream || (recovered.kind === 'finished' ? recovered.jobId : null)
      if (!jobId) return
      const reply = await fetchJob(jobId)
      if (!mounted || runStore.getSnapshot().epoch !== epoch || reply.kind !== 'snapshot') return
      if (linkedStream && reply.data.job?.kind !== 'stream') return
      if (!['done', 'error', 'cancelled'].includes(reply.data.status)) {
        await restore({ ...(reply.data.job || {}), job_id: jobId } as ActiveJob, 'resumed', current)
        return
      }
      results.reset({ platform: reply.data.job?.params?.platform,
        burnSubs: reply.data.job?.params?.burn_subs, vertical: reply.data.job?.params?.vertical })
      setLogs(appendLog([], reply.data.log_lines || []))
      runStore.adopt(jobId, reply.data)
      results.snapshot(jobId, reply.data)
      results.settle(jobId, reply.data)
      setNote('finished')
      runStore.forget(jobId)
    }).catch(() => { /* Missing recovery is retried by RunStore discovery. */ })
    return () => { mounted = false; watchStop.current?.(); watchStop.current = null }
  }, [restore, run.epoch, results])

  const liveEnabled = health.data?.stream === true
  const ready = Boolean(form.platform) && (form.mode !== 'stream' || liveEnabled) && canStart({ healthReady: health.status === 'ready',
    sending, watching: run.active, quotaBlocked: !!quota.quotaBlock })

  const showFailure = useCallback((result: LaunchResult) => {
    if (result.kind === 'invalid') {
      const issue = result.issue
      const missingNames = {
        resolution: t('lbl_resolution', 'Качество видео'),
        cutQuality: t('lbl_cut_quality', 'Точность нарезки'),
        vertical: t('lbl_format', 'Формат кадра'),
      }
      setError(t(issue.key, 'Проверьте настройки нарезки.')
        .replace('{min}', String(issue.min ?? '')).replace('{max}', String(issue.max ?? ''))
        .replace('{list}', (issue.missing ?? []).map(field => missingNames[field]).join(', ')))
      const field = issue.field === 'looks' ? issue.missing?.[0] || 'resolution' : issue.field
      document.getElementById(field)?.focus({ preventScroll: true })
    } else if (result.kind === 'quota') setError(result.message)
    else if (result.kind === 'unconfirmed') setError(t('err_offline', 'Нет связи с сервером. Попробуйте позже.'))
    else if (result.kind === 'uncertain')
      setError(t('js_run_uncertain', 'Сервер мог принять задание. Проверяем активный прогон; повторите позже, если он не появился.'))
    else if (result.kind === 'refused') {
      const decision = result.decision
      // P e929ede: пауза, объявленная при запуске, закрывает форму до проверки здоровья.
      if (result.reply.kind === 'refused' && result.reply.code === 'pilot_paused')
        void healthStore.refresh().catch(() => {})
      if (decision.action !== 'show') return
      setResend(decision.resend === true)
      const text = decision.quota ? quota.quotaRefusal(result.reply.kind === 'refused' ? result.reply.detail : null)
        : result.reply.kind === 'refused' && !decision.key.startsWith('stream_') ? errorText(t, result.reply.detail) : ''
      setError(decision.retryAfter !== undefined
        ? t(decision.key, decision.fallback).replace('{seconds}', String(decision.retryAfter))
        : text || decision.detail || t(decision.key || 'err_start', decision.fallback))
    }
  }, [t, quota, healthStore])

  const submitForm = useCallback(async (input: RunFormState) => {
    if (sendingRef.current || runStore.getSnapshot().active || health.status !== 'ready') return
    sendingRef.current = true
    setSending(true)
    setError(null)
    setResend(false)
    const snapshot = runStore.getSnapshot()
    try {
      const result = await startRun(input, { epoch: snapshot.epoch,
        currentEpoch: () => runStore.getSnapshot().epoch, owner: snapshot.owner,
        actor: null, quotaBlock: input.sourceStreamJobId ? '' : quota.quotaBlock, devMode, staged,
        headers: devHeaders() as Record<string, string>,
      })
      if (result.kind === 'accepted') {
        results.reset({ platform: result.body.platform, vertical: result.body.vertical, burnSubs: result.body.burn_subs })
        watch(result.jobId, null, 'live', result.body.mode === 'stream' ? 'stream' : 'run')
      } else if (result.kind === 'existing') {
        const current = () => runStore.getSnapshot().epoch === snapshot.epoch
        if (result.jobKind && result.jobKind !== 'extend') {
          const state = await fetchJob(result.jobId)
          if (!current()) return
          if (state.kind === 'snapshot' && state.data.job) {
            if (['done', 'error', 'cancelled'].includes(state.data.status)) {
              results.reset({ platform: state.data.job.params?.platform, vertical: state.data.job.params?.vertical })
              runStore.adopt(result.jobId, state.data)
              results.settle(result.jobId, state.data)
            } else await restore(state.data.job, 'conflict', current)
            return
          }
        }
        const recovered = await runStore.recover({ fresh: true })
        if (!current()) return
        if (recovered.kind === 'active') await restore(recovered.job, 'conflict', current)
        else setError(t('js_run_uncertain', 'Задание уже запущено. Обновите страницу, чтобы увидеть его.'))
      } else if (result.kind === 'signin') window.dispatchEvent(new CustomEvent('peakclip:need-account'))
      else if (result.kind !== 'stale') showFailure(result)
    } finally {
      sendingRef.current = false
      setSending(false)
    }
  }, [health.status, quota.quotaBlock, devMode, staged, watch, restore, showFailure, t, results])

  const launch = useCallback(() => { if (ready) void submitForm(form) }, [ready, form, submitForm])

  const cancel = useCallback(async () => {
    const jobId = runStore.getSnapshot().jobId
    const epoch = runStore.getSnapshot().epoch
    if (!jobId || cancelling) return
    setCancelling(true)
    setCancelError(null)
    const result = await cancelJob(jobId, { strict: true })
    if (runStore.getSnapshot().epoch !== epoch || runStore.getSnapshot().jobId !== jobId) return
    if (result.kind === 'accepted' || result.kind === 'gone') return
    setCancelling(false)
    if (result.kind === 'signin') window.dispatchEvent(new CustomEvent('peakclip:need-account'))
    setCancelError(t('err_cancel_failed', 'Остановить не получилось: сервер не ответил. Попробуйте ещё раз.'))
  }, [cancelling, t])

  return { run, ready, sending, cancelling, error, resend, note, watchEvent, logs, cancelError, liveEnabled, submitForm,
    healthNote: healthNotice(health, t),
    quotaHint: quota.hint?.text || null, limits: quota.limits, launch, cancel, setStaged,
  }
}
