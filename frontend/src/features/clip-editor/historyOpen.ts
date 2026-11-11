import type { JobStatus } from '../../shared/api/jobTypes'
import type { StateReply } from '../../shared/api/jobs'
import type { EditorIntent } from './editorHost'

export interface HistoryOpenDeps {
  fetchJob(jobId: string): Promise<StateReply>
  epoch(): number
  titleMetaReady(): Promise<unknown>
  signIn(): void
  unavailable(): void
  empty(): void
  apply(jobId: string, candidateId: string | null, intent: EditorIntent, data: JobStatus): void
}

/** Owns a history page's pending editor opens. The ticket orders clicks from
 * one account; the run epoch rejects replies from an earlier account. */
export function createHistoryOpen(deps: HistoryOpenDeps) {
  let ticket = 0

  async function open(jobId: string, candidateId: string | null, intent: EditorIntent = null): Promise<void> {
    const mine = ++ticket
    const epoch = deps.epoch()
    const current = () => mine === ticket && epoch === deps.epoch()
    let data: JobStatus
    try {
      const reply = await deps.fetchJob(jobId)
      if (!current()) return
      if (reply.kind === 'signin') { deps.signIn(); return }
      if (reply.kind !== 'snapshot') throw new Error('job state unavailable')
      data = reply.data
    } catch {
      if (!current()) return
      deps.unavailable()
      return
    }
    if (!current()) return
    if (!(data.clips || []).length) { deps.empty(); return }
    await deps.titleMetaReady()
    if (!current()) return
    deps.apply(jobId, candidateId, intent, data)
  }

  function dispose(): void { ticket += 1 }

  return { open, dispose }
}
