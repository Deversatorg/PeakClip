import { createClipDeletes, type ClipDeleteDeps } from '../clips/clipDeletes'
import { createClipExtension, type ClipExtensionDeps } from '../clips/clipExtension'
import { createTitleBurn, type TitleBurnDeps } from './titleBurn'
import { createFramingActions, type FramingActionDeps } from './framingActions'

export interface EditorOperationPorts {
  deletes: ClipDeleteDeps
  extension: ClipExtensionDeps
  titleBurn: TitleBurnDeps
  framing: FramingActionDeps
}

/** One controller set for the lifetime of the editor page. The page supplies
 * UI effects while the remaining legacy adapters are being removed. */
export function createEditorOperations(ports: EditorOperationPorts) {
  return {
    clipDeletes: createClipDeletes(ports.deletes),
    clipExtension: createClipExtension(ports.extension),
    titleBurn: createTitleBurn(ports.titleBurn),
    framingActions: createFramingActions(ports.framing),
  }
}

export type EditorOperations = ReturnType<typeof createEditorOperations>
