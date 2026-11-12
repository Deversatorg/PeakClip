import { initLegacy } from '../../legacy'
import { createEditorPageContext } from './editorPageContext'
import { startEditorPageEffects } from './editorPageEffects'
import type { EditorProvider } from './editorProvider'
import type { EditorRuntime } from './editorRuntime'

/* Вход редактора страницы (порция 6.6г-а): единственное, что загружает хост
   (editorHost) на главной и в истории. Преемник initLegacy: сборка страницы
   переезжает сюда частями, legacy.js получает готовый контекст и в конце
   этапа исчезает (план 6.6г в 86-stage6.md).

   Снятие в прежнем порядке: сначала то, что сняла бы страница (открытие из
   истории, результаты, команды окна и набора), затем слушатели страницы и
   оболочки карточек. */
export function startEditorPage(provider: EditorProvider): EditorRuntime {
  const { page, release } = createEditorPageContext(provider)
  const legacy = initLegacy(provider, page)
  startEditorPageEffects(page, legacy.effects)
  return {
    openRunForEditing: legacy.openRunForEditing,
    dispose() {
      legacy.dispose()
      release()
    },
  }
}
