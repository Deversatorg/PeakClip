import { createRunFlags, type RunFlagsStore } from '../clips/runFlags'
import { createClipCardShellHost } from './clipCardShellHost.jsx'
import type { EditorProvider } from './editorProvider'

/* Контекст страницы редактора (порция 6.6г-а; план — 86-stage6.md, «План
   6.6г»). То, что сборка страницы создаёт до всего остального и отдаёт
   остальным частям: legacy.js (пока он есть), а затем renderResults и
   эффектам страницы. Сгруппировано по областям; новые области (cards,
   actions) добавляются по мере переноса сборки из legacy.js. */

export type CardShellHost = ReturnType<typeof createClipCardShellHost>

export interface EditorPageContext {
  readonly provider: EditorProvider
  /** Прогон: задание и последний ответ (у провайдера), флаги законченного прогона. */
  readonly run: {
    readonly snapshot: EditorProvider['runSnapshot']
    readonly flags: RunFlagsStore
  }
  /** Вид: окно клипа, оболочки карточек, сигнал снятия слушателей страницы. */
  readonly view: {
    readonly session: EditorProvider['session']
    readonly cardShells: CardShellHost
    readonly signal: AbortSignal
  }
}

/** Контекст и его снятие: слушатели страницы, затем оболочки карточек. */
export function createEditorPageContext(provider: EditorProvider): {
  page: EditorPageContext
  release(): void
} {
  const listeners = new AbortController()
  const cardShells = createClipCardShellHost(provider.session)
  const page: EditorPageContext = {
    provider,
    run: { snapshot: provider.runSnapshot, flags: createRunFlags() },
    view: { session: provider.session, cardShells, signal: listeners.signal },
  }
  return {
    page,
    release() {
      listeners.abort()
      cardShells.disposeOwned()
    },
  }
}
