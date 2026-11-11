import type { EditorProvider } from './editorProvider'

export type EditorIntent = 'edit' | 'burn' | null

export interface EditorRuntime {
  openRunForEditing(jobId: string, candidateId: string | null, intent?: EditorIntent): Promise<void> | void
  dispose?(): void
}

/** The lazy module still contains the page adapter until stage 6. */
export interface EditorModule {
  initLegacy(provider: EditorProvider): EditorRuntime
}
