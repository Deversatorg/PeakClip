import { clipServerKey, type ClipKeys } from '../clips/clipRules'

/** A clip as the server sent it; only its key is read here. */
export type RunClip = ClipKeys

export interface EditorRunSnapshot {
  jobId: string | null
  clips: RunClip[]
  partial: boolean
}

const EMPTY: EditorRunSnapshot = Object.freeze({ jobId: null, clips: [], partial: false }) as EditorRunSnapshot

/** The latest server clip list for one mounted editor page. Closing its dialog
 * does not end the run or discard this list; disposing the page does.
 *
 * The clip list is kept as the server sent it: undoing a delete brings the
 * clip back from here instead of asking the server again. The snapshot object
 * changes only when a value changes, so React can read it with
 * useSyncExternalStore. */
export function createEditorRunSnapshot() {
  let snapshot = EMPTY
  const listeners = new Set<() => void>()
  const publish = (next: EditorRunSnapshot): void => {
    if (next.jobId === snapshot.jobId && next.clips === snapshot.clips && next.partial === snapshot.partial) return
    snapshot = next
    for (const listener of listeners) listener()
  }

  return {
    getSnapshot: (): EditorRunSnapshot => snapshot,
    subscribe(listener: () => void): () => void {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    get jobId(): string | null { return snapshot.jobId },
    get clips(): RunClip[] { return snapshot.clips },
    get partial(): boolean { return snapshot.partial },
    setJob(value: string | null): void { publish({ ...snapshot, jobId: value }) },
    setClips(value: RunClip[] | null | undefined, isPartial: boolean): void {
      publish({ ...snapshot, clips: value || [], partial: !!isPartial })
    },
    dropClip(serverKey: string): void {
      publish({ ...snapshot, clips: snapshot.clips.filter(clip => clipServerKey(clip) !== serverKey) })
    },
    reset(): void { publish(EMPTY) },
  }
}

export type EditorRunSnapshotStore = ReturnType<typeof createEditorRunSnapshot>
