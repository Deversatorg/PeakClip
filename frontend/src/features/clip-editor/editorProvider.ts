import { createEditorOperationProvider } from './editorOperationProvider'
import type { EditorOperations } from './editorOperations'
import { createEditorResultChannel } from './editorResultChannel'
import { EditorSession } from './editorSession'

export interface StageCommands {
  close(): void
  step(delta: number): void
  release(): void
}

/** One provider per React page. It exists before the lazy editor loads and is
 * independent of whether the clip dialog is open. */
export function createEditorProvider() {
  const operations = createEditorOperationProvider<EditorOperations>()
  const resultChannel = createEditorResultChannel()
  const session = new EditorSession()
  let stage: StageCommands | null = null
  const commands: StageCommands = {
    close: () => stage?.close(),
    step: delta => stage?.step(delta),
    release: () => stage?.release(),
  }

  return {
    operations,
    resultChannel,
    results: resultChannel.results,
    session,
    commands,
    bindStage(next: StageCommands): () => void {
      stage = next
      return () => { if (stage === next) stage = null }
    },
  }
}

export type EditorProvider = ReturnType<typeof createEditorProvider>
