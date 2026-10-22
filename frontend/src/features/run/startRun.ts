import { fetchMe } from '../../shared/api/account'
import { fetchActiveJob, LAUNCH_TIMEOUT_MS, startJob, type ActiveReply, type StartReply, type SubmitOptions } from '../../shared/api/jobs'
import type { JobRequestBody } from '../../shared/api/jobTypes'
import { ownerTag } from '../../shared/storage/runMark'
import { buildJobBody, parseStartTime, validateForm, type FormIssue, type RunFormState } from './formModel'
import { startFailure, type FailureDecision } from './startFailure'

export type LaunchResult =
  | { kind: 'signin' | 'unconfirmed' | 'stale' }
  | { kind: 'invalid'; issue: FormIssue }
  | { kind: 'quota'; message: string }
  | { kind: 'accepted'; jobId: string; body: JobRequestBody }
  | { kind: 'existing'; jobId: string }
  | { kind: 'uncertain'; reply: StartReply | null }
  | { kind: 'refused'; reply: StartReply; decision: FailureDecision }

export interface LaunchDeps {
  /** Snapshot before the first await; an old account may never update the new screen. */
  epoch: number
  currentEpoch: () => number
  /** Fallback for local auth-less mode; an authenticated response supplies its own actor. */
  actor: string | null
  /** Known owner fingerprint from RunStore; a different account may reply before its event arrives. */
  owner?: string | null
  quotaBlock: string
  devMode: boolean
  staged: { available: boolean; allowed: boolean } | null
  headers?: Record<string, string>
  checkAccount?: () => Promise<{ status: number; data?: { id?: unknown; email?: unknown } | null }>
  submit?: (body: JobRequestBody, options: SubmitOptions) => Promise<StartReply>
  recover?: () => Promise<ActiveReply>
}

/** One attempt only. A lost response may have created a job, so discover it
 * before presenting an uncertain result and never issue another POST here. */
export async function startRun(form: RunFormState, deps: LaunchDeps): Promise<LaunchResult> {
  const current = () => deps.currentEpoch() === deps.epoch
  let account: { status: number; data?: { id?: unknown; email?: unknown } | null }
  try { account = await (deps.checkAccount || (() => fetchMe()))() }
  catch { return current() ? { kind: 'unconfirmed' } : { kind: 'stale' } }
  if (!current()) return { kind: 'stale' }
  if (account.status === 401) return { kind: 'signin' }
  if (account.status >= 500) return { kind: 'unconfirmed' }
  if (deps.owner && account.data?.email && ownerTag({ email: String(account.data.email) }) !== deps.owner)
    return { kind: 'stale' }

  const issue = validateForm(form, deps.devMode)
  if (issue) return { kind: 'invalid', issue }
  if (deps.quotaBlock) return { kind: 'quota', message: deps.quotaBlock }
  const typedStart = form.platform === 'youtube' && form.mode === 'sequential'
    ? parseStartTime(form.seqStartText) : null
  const body = buildJobBody(typedStart === null ? form : { ...form, seqStart: typedStart }, deps.devMode, deps.staged)

  const actor = account.data ? String(account.data.id || account.data.email || deps.actor || 'user') : deps.actor
  let reply: StartReply | null = null
  try {
    reply = await (deps.submit || startJob)(body, {
      actor, timeoutMs: LAUNCH_TIMEOUT_MS, headers: deps.headers,
    })
  } catch { /* Header construction and an unexpected transport error are uncertain too. */ }
  if (!current()) return { kind: 'stale' }
  if (reply?.kind === 'accepted') return { kind: 'accepted', jobId: reply.jobId, body }
  if (reply?.kind === 'signin') return { kind: 'signin' }

  if (reply === null || reply.kind === 'lost' || reply.status === 409) {
    let active: ActiveReply
    try { active = await (deps.recover || fetchActiveJob)() }
    catch { active = { kind: 'failed', reason: 'network', status: 0 } }
    if (!current()) return { kind: 'stale' }
    if (active.kind === 'job') return { kind: 'existing', jobId: active.job.job_id }
    if (reply === null || reply.kind === 'lost') return { kind: 'uncertain', reply }
  }
  return { kind: 'refused', reply: reply!, decision: startFailure(reply!) }
}
