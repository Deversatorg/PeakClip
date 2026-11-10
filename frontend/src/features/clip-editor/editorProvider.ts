import { createEditorOperationProvider } from './editorOperationProvider'
import type { EditorOperations } from './editorOperations'
import { createEditorResultChannel } from './editorResultChannel'
import { createEditorRunSnapshot } from '../run/editorRunSnapshot'
import { EditorSession } from './editorSession'
import type { EditorIntent, EditorModule, EditorRuntime } from './editorRuntime'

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
  const runSnapshot = createEditorRunSnapshot()
  const session = new EditorSession()
  let runtime: EditorRuntime | null = null
  let stage: StageCommands | null = null
  const commands: StageCommands = {
    close: () => stage?.close(),
    step: delta => stage?.step(delta),
    release: () => stage?.release(),
  }

  const provider = {
    operations,
    resultChannel,
    runSnapshot,
    results: resultChannel.results,
    session,
    commands,
    get ready() { return runtime !== null },
    mount(module: EditorModule): void {
      if (runtime) throw new Error('Editor is already mounted on this page')
      runtime = module.initLegacy(provider)
    },
    open(jobId: string, candidateId: string | null, intent: EditorIntent = null): Promise<void> | void {
      return runtime?.openRunForEditing(jobId, candidateId, intent)
    },
    dispose(): void {
      const current = runtime
      runtime = null
      current?.dispose?.()
      runSnapshot.reset()
    },
    bindStage(next: StageCommands): () => void {
      stage = next
      return () => { if (stage === next) stage = null }
    },
  }
  return provider
}

export type EditorProvider = ReturnType<typeof createEditorProvider>
