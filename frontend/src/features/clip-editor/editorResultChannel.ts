/** Result delivery belongs to one mounted editor page. Run recovery can finish
 * before the lazy card renderer loads, so only the latest pending operation of
 * each kind is kept until that renderer binds. */
export interface ResultsResetOptions {
  platform?: string
  burnSubs?: boolean
  vertical?: string
}

export interface ResultsSnapshot {
  run_id?: string | null
  status?: string | null
  clips?: Array<Record<string, unknown>> | null
  comparison?: unknown
  sequential?: unknown
  single_clip?: unknown
  ranking_groups?: unknown
  extension?: unknown
  progress?: {
    moments?: unknown[]
    signal?: { duration: number; values: number[] }
    vod?: { duration?: number }
  }
  plot_url?: string | null
  run_status?: string | null
  error?: string | null
}

export interface ResultsPort {
  reset(options?: ResultsResetOptions): void
  snapshot(jobId: string, data: ResultsSnapshot): void
  settle(jobId: string, data: ResultsSnapshot): void
}

type Operation =
  | { kind: 'reset'; options?: ResultsResetOptions }
  | { kind: 'snapshot' | 'settle'; jobId: string; data: ResultsSnapshot }

export function createEditorResultChannel() {
  let renderer: ResultsPort | null = null
  let pending: Operation[] = []

  function forward(operation: Operation, target: ResultsPort): void {
    if (operation.kind === 'reset') target.reset(operation.options)
    else if (operation.kind === 'snapshot') target.snapshot(operation.jobId, operation.data)
    else target.settle(operation.jobId, operation.data)
  }

  function dispatch(operation: Operation): void {
    if (renderer) { forward(operation, renderer); return }
    if (operation.kind === 'reset') pending = []
    else pending = pending.filter(previous =>
      previous.kind === 'reset' || previous.jobId !== operation.jobId || previous.kind !== operation.kind)
    pending.push(operation)
  }

  const results: ResultsPort = {
    reset: options => dispatch({ kind: 'reset', options }),
    snapshot: (jobId, data) => dispatch({ kind: 'snapshot', jobId, data }),
    settle: (jobId, data) => dispatch({ kind: 'settle', jobId, data }),
  }

  return {
    results,
    bind(target: ResultsPort): () => void {
      renderer = target
      const replay = pending
      pending = []
      for (const operation of replay) {
        if (renderer !== target) break
        forward(operation, target)
      }
      return () => { if (renderer === target) renderer = null }
    },
  }
}

export type EditorResultChannel = ReturnType<typeof createEditorResultChannel>
