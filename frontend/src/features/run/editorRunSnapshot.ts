import { clipServerKey } from '../clips/clipRules'

export type RunClip = { uid?: string; clip?: string; [key: string]: unknown }

export interface EditorRunSnapshot {
  jobId: string | null
  clips: RunClip[]
  partial: boolean
}

/** The latest server clip list for one mounted editor page. Closing its dialog
 * does not end the run or discard this list; disposing the page does. */
export function createEditorRunSnapshot() {
  let jobId: string | null = null
  let clips: RunClip[] = []
  let partial = false

  return {
    getSnapshot: (): EditorRunSnapshot => ({ jobId, clips, partial }),
    setJob(value: string | null): void { jobId = value },
    setClips(value: RunClip[] | null | undefined, isPartial: boolean): void {
      clips = value || []
      partial = !!isPartial
    },
    dropClip(serverKey: string): void {
      clips = clips.filter(clip => clipServerKey(clip) !== serverKey)
    },
    reset(): void { jobId = null; clips = []; partial = false },
  }
}
