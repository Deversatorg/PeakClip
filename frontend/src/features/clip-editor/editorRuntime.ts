import type { EditorProvider } from './editorProvider'

export type EditorIntent = 'edit' | 'burn' | null

export interface EditorRuntime {
  openRunForEditing(jobId: string, candidateId: string | null, intent?: EditorIntent): Promise<void> | void
  dispose?(): void
}

/** Лениво загружаемый вход редактора страницы (editorPage, 6.6г-а). */
export interface EditorModule {
  startEditorPage(provider: EditorProvider): EditorRuntime
}
