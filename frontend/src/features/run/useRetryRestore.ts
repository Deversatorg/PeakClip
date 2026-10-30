import { useEffect, useState } from 'react'
import { fetchJob, READ_TIMEOUT_MS, type StateReply } from '../../shared/api/jobs'
import { runStore, type Recovery } from './runStore'
import { retryForm, type RetryParams } from './retryForm'
import type { RunFormState } from './formModel'

export type RetryNote = { kind: 'ready' | 'unavailable' } | null

export interface RetryDeps {
  location: () => Location
  replaceUrl: (url: string) => void
  recover: () => Promise<Recovery>
  job: (jobId: string) => Promise<StateReply>
  epoch: () => number
  forget: (jobId: string) => void
}

const browserDeps: RetryDeps = {
  location: () => window.location,
  replaceUrl: url => window.history.replaceState(window.history.state, '', url),
  recover: () => runStore.recover(),
  job: jobId => fetchJob(jobId, null, { timeoutMs: READ_TIMEOUT_MS }),
  epoch: () => runStore.getSnapshot().epoch,
  forget: jobId => runStore.forget(jobId),
}

/** «Повторить с этими настройками» из истории (P f52b3c1): /?retryRun=<id>.
 * Идущее задание важнее: тогда форма показывает его, а ссылка ждёт. Иначе
 * поля заполняются сохранёнными настройками прогона, ничего не отправляется.
 * Новая эпоха аккаунта (вход после 401, смена аккаунта) пробует снова. */
export function useRetryRestore(epoch: number, current: () => RunFormState, devMode: boolean,
  apply: (form: RunFormState) => void, deps: RetryDeps = browserDeps): RetryNote {
  const [note, setNote] = useState<RetryNote>(null)
  useEffect(() => {
    const retryId = new URLSearchParams(deps.location().search).get('retryRun')
    if (!retryId) return
    let alive = true
    const stale = () => !alive || deps.epoch() !== epoch
    void (async () => {
      const recovered = await deps.recover()
      if (stale() || recovered.kind === 'active' || recovered.kind === 'stale') return
      const reply = await deps.job(retryId)
      if (stale()) return
      if (reply.kind === 'signin') {
        window.dispatchEvent(new CustomEvent('peakclip:need-account'))
        return
      }
      const form = reply.kind === 'snapshot'
        ? retryForm(reply.data.status, (reply.data.job as { retry_params?: RetryParams } | undefined)?.retry_params,
          current(), devMode)
        : null
      if (!form) {
        setNote({ kind: 'unavailable' })
        return
      }
      apply(form)
      deps.forget(retryId)
      const address = new URL(deps.location().href)
      address.searchParams.delete('retryRun')
      deps.replaceUrl(address.pathname + address.search + address.hash)
      setNote({ kind: 'ready' })
    })().catch(() => { if (!stale()) setNote({ kind: 'unavailable' }) })
    return () => { alive = false }
  // current/apply are read at the moment of restoring; the epoch starts a new attempt.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [epoch, devMode])
  return note
}
