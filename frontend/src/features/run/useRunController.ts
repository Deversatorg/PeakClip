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
      if (event.data.log_lines?.length) setLogs(previous => [...previous, ...event.data.log_lines])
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

  const watch = useCallback((jobId: string, startedAt: string | null, kind: RunNote) => {
    watchStop.current?.()
    watchStop.current = runStore.watch(jobId, startedAt, onWatch)
    setNote(kind)
    setWatchEvent(null)
    setCancelling(false)
    setCancelError(null)
    setLogs([])
    void runStore.tick()
  }, [onWatch])

  const restore = useCallback((job: ActiveJob, kind: RunNote) => {
    if (job.kind === 'extend') return
    results.reset({ platform: job.params?.platform, burnSubs: job.params?.burn_subs,
      vertical: job.params?.vertical })
    watch(job.job_id, job.started_at || job.queued_at, kind)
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
      if (recovered.kind === 'active') {
        if (recovered.job.kind === 'extend' && recovered.job.parent_id) {
          // An extension is a separate active job. Its parent already owns the
          // clips, so restore that finished run while the extension keeps the
          // start button locked and the editor polls for newly added clips.
          const parentId = recovered.job.parent_id
          const parent = await fetchJob(parentId)
          if (!mounted || runStore.getSnapshot().epoch !== epoch || parent.kind !== 'snapshot') return
          results.reset({ platform: parent.data.job?.params?.platform,
            burnSubs: parent.data.job?.params?.burn_subs, vertical: parent.data.job?.params?.vertical })
          setLogs(parent.data.log_lines || [])
          results.snapshot(parentId, parent.data)
          results.settle(parentId, parent.data)
          return
        }
        restore(recovered.job, 'resumed')
        return
      }
      if (recovered.kind !== 'finished') return
      const reply = await fetchJob(recovered.jobId)
      if (!mounted || runStore.getSnapshot().epoch !== epoch || reply.kind !== 'snapshot') return
      if (!['done', 'error', 'cancelled'].includes(reply.data.status)) {
        restore({ ...(reply.data.job || {}), job_id: recovered.jobId } as ActiveJob, 'resumed')
        return
      }
      results.reset({ platform: reply.data.job?.params?.platform,
        burnSubs: reply.data.job?.params?.burn_subs, vertical: reply.data.job?.params?.vertical })
      setLogs(reply.data.log_lines || [])
      runStore.adopt(recovered.jobId, reply.data)
      results.snapshot(recovered.jobId, reply.data)
      results.settle(recovered.jobId, reply.data)
      setNote('finished')
      runStore.forget(recovered.jobId)
    }).catch(() => { /* Missing recovery is retried by RunStore discovery. */ })
    return () => { mounted = false; watchStop.current?.(); watchStop.current = null }
  }, [restore, run.epoch, results])

  const ready = Boolean(form.platform) && canStart({ healthReady: health.status === 'ready',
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
        : result.reply.kind === 'refused' ? errorText(t, result.reply.detail) : ''
      setError(decision.retryAfter !== undefined
        ? t(decision.key, decision.fallback).replace('{seconds}', String(decision.retryAfter))
        : text || decision.detail || t(decision.key || 'err_start', decision.fallback))
    }
  }, [t, quota, healthStore])

  const launch = useCallback(async () => {
    if (sendingRef.current || !ready) return
    sendingRef.current = true
    setSending(true)
    setError(null)
    setResend(false)
    const snapshot = runStore.getSnapshot()
    try {
      const result = await startRun(form, { epoch: snapshot.epoch,
        currentEpoch: () => runStore.getSnapshot().epoch, owner: snapshot.owner,
        actor: null, quotaBlock: quota.quotaBlock, devMode, staged,
        headers: devHeaders() as Record<string, string>,
      })
      if (result.kind === 'accepted') {
        results.reset({ platform: result.body.platform, vertical: result.body.vertical })
        watch(result.jobId, null, 'live')
      } else if (result.kind === 'existing') {
        const recovered = await runStore.recover({ fresh: true })
        if (recovered.kind === 'active') restore(recovered.job, 'conflict')
        else setError(t('js_run_uncertain', 'Задание уже запущено. Обновите страницу, чтобы увидеть его.'))
      } else if (result.kind === 'signin') window.dispatchEvent(new CustomEvent('peakclip:need-account'))
      else if (result.kind !== 'stale') showFailure(result)
    } finally {
      sendingRef.current = false
      setSending(false)
    }
  }, [ready, form, quota.quotaBlock, devMode, staged, watch, restore, showFailure, t, results])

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

  return { run, ready, sending, cancelling, error, resend, note, watchEvent, logs, cancelError,
    healthNote: healthNotice(health, t),
    quotaHint: quota.hint?.text || null, limits: quota.limits, launch, cancel, setStaged,
  }
}
