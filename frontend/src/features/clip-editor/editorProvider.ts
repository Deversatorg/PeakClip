import { createEditorOperationProvider } from './editorOperationProvider'
import type { EditorOperations } from './editorOperations'
import { createEditorResultChannel } from './editorResultChannel'
import { createEditorRunSnapshot } from '../run/editorRunSnapshot'
import { EditorSession } from './editorSession'
import { createStageManageStore } from './stageManageStore'
import type { EditorIntent, EditorModule, EditorRuntime } from './editorRuntime'

export interface StageCommands {
  /** Открыть клип по ключу карточки (клик плитки). */
  open(key: string): void
  close(): void
  step(delta: number): void
  release(): void
}

/** Управление набором клипов: кнопки плитки, окна, полосы над колодой и
 *  «Выбрать момент». Что разрешено и что сказать человеку, решает страница. */
export interface ManageCommands {
  /** Удалить клип; fromTile — нажато на плитке (фокус уходит к соседу). */
  remove(serverKey: string, fromTile: boolean): void
  replace(serverKey: string): void
  /** То же для клипа, открытого в окне. */
  removeOpen(): void
  replaceOpen(): void
  /** «+ Ещё клип»: кнопка выключается, пока операция отправляется. */
  add(button: { disabled: boolean } | null): void
  toggleMoments(): void
}

/** One provider per React page. It exists before the lazy editor loads and is
 * independent of whether the clip dialog is open. */
export function createEditorProvider() {
  const operations = createEditorOperationProvider<EditorOperations>()
  const resultChannel = createEditorResultChannel()
  const runSnapshot = createEditorRunSnapshot()
  const session = new EditorSession()
  const stageManage = createStageManageStore()
  let runtime: EditorRuntime | null = null
  let stage: StageCommands | null = null
  let manageBound: ManageCommands | null = null
  const commands: StageCommands = {
    open: key => stage?.open(key),
    close: () => stage?.close(),
    step: delta => stage?.step(delta),
    release: () => stage?.release(),
  }
  const manage: ManageCommands = {
    remove: (serverKey, fromTile) => manageBound?.remove(serverKey, fromTile),
    replace: serverKey => manageBound?.replace(serverKey),
    removeOpen: () => manageBound?.removeOpen(),
    replaceOpen: () => manageBound?.replaceOpen(),
    add: button => manageBound?.add(button),
    toggleMoments: () => manageBound?.toggleMoments(),
  }

  const provider = {
    operations,
    resultChannel,
    runSnapshot,
    results: resultChannel.results,
    session,
    stageManage,
    commands,
    manage,
    get ready() { return runtime !== null },
    mount(module: EditorModule): void {
      if (runtime) throw new Error('Editor is already mounted on this page')
      runtime = module.startEditorPage(provider)
    },
    open(jobId: string, candidateId: string | null, intent: EditorIntent = null): Promise<void> | void {
      return runtime?.openRunForEditing(jobId, candidateId, intent)
    },
    dispose(): void {
      const current = runtime
      runtime = null
      current?.dispose?.()
      runSnapshot.reset()
      stageManage.clear()
    },
    bindStage(next: StageCommands): () => void {
      stage = next
      return () => { if (stage === next) stage = null }
    },
    bindManage(next: ManageCommands): () => void {
      manageBound = next
      return () => { if (manageBound === next) manageBound = null }
    },
  }
  return provider
}

export type EditorProvider = ReturnType<typeof createEditorProvider>
