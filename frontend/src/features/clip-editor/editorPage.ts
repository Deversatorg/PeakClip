import { createEditorPageContext } from './editorPageContext'
import { startEditorPageEffects } from './editorPageEffects'
import { wireEditorPage } from './editorPageWiring'
import type { EditorProvider } from './editorProvider'
import type { EditorRuntime } from './editorRuntime'

/* Вход редактора страницы (порция 6.6г-а): единственное, что загружает хост
   (editorHost) на главной и в истории. Экземпляры собирает контекст
   (editorPageContext), связывает их проводка (editorPageWiring) — преемница
   initLegacy из удалённого legacy.js (план 6.6г в 86-stage6.md).

   Канал результатов привязывается здесь, после сборки (6.6г-а2): накопленные
   ответы прогона он отдаёт сразу, и раскладка идёт по собранной странице.

   Снятие: то, что снимает страница (открытие из истории, команды окна и
   набора), затем канал результатов, слушатели страницы и оболочки карточек.
   Всё синхронно: между шагами событий нет. */
export function startEditorPage(provider: EditorProvider): EditorRuntime {
  const { page, release } = createEditorPageContext(provider)
  const wiring = wireEditorPage(page)
  // Канал отдаёт накопленные ответы прогона сразу при привязке: раскладывать
  // их можно только по собранной странице, с функциями для портов карточки.
  if (!page.late.api || !page.late.actions) throw new Error('Проводка страницы не отдала функции для действий редактора')
  const stopResults = provider.resultChannel.bind(wiring.results)
  startEditorPageEffects(page, wiring.effects)
  return {
    openRunForEditing: wiring.openRunForEditing,
    dispose() {
      wiring.dispose()
      stopResults()
      release()
    },
  }
}
