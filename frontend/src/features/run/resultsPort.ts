/** Narrow bridge from the React run flow to the legacy-owned clip/editor UI. */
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

let registeredPort: ResultsPort | null = null
type ResultsOperation =
  | { kind: 'reset'; options?: ResultsResetOptions }
  | { kind: 'snapshot' | 'settle'; jobId: string; data: ResultsSnapshot }
let pendingOperations: ResultsOperation[] = []

/** Register the currently mounted legacy result islands. A later initLegacy
 * replaces an earlier registration, and cleanup cannot unregister that newer
 * owner. */
export function registerResultsPort(port: ResultsPort): () => void {
  registeredPort = port
  const pending = pendingOperations
  pendingOperations = []
  for (const operation of pending) {
    if (registeredPort !== port) break
    if (operation.kind === 'reset') port.reset(operation.options)
    else if (operation.kind === 'snapshot') port.snapshot(operation.jobId, operation.data)
    else port.settle(operation.jobId, operation.data)
  }
  return () => {
    if (registeredPort === port) registeredPort = null
  }
}

function dispatch(operation: ResultsOperation): void {
  if (!registeredPort) {
    if (operation.kind === 'reset') pendingOperations = []
    else pendingOperations = pendingOperations.filter(previous =>
      previous.kind === 'reset' || previous.jobId !== operation.jobId || previous.kind !== operation.kind)
    pendingOperations.push(operation)
    return
  }
  if (operation.kind === 'reset') registeredPort.reset(operation.options)
  else if (operation.kind === 'snapshot') registeredPort.snapshot(operation.jobId, operation.data)
  else registeredPort.settle(operation.jobId, operation.data)
}

/** React callers use this stable facade; calls before legacy has mounted are
 * harmless and do not create a watcher or make a network request. */
export const resultsPort: ResultsPort = {
  reset: options => dispatch({ kind: 'reset', options }),
  snapshot: (jobId, data) => dispatch({ kind: 'snapshot', jobId, data }),
  settle: (jobId, data) => dispatch({ kind: 'settle', jobId, data }),
}
