import { createRunFlags, type RunFlagsStore } from '../clips/runFlags'
import { createClipCardShellHost } from './clipCardShellHost.jsx'
import type { EditorProvider } from './editorProvider'
import { createEditorPageCards, type EditorPageCards, type LatePage } from './editorPageCards'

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
  /** Действия карточки (6.6г-а2): оформление и текст названия, субтитры. */
  readonly cards: EditorPageCards
  /** Функции страницы из legacy.js для портов действий; страница кладёт их
      сама до привязки канала результатов (6.6г-а2, уйдёт в 6.6г-б). */
  readonly late: LatePage
}

/** Контекст и его снятие: слушатели страницы, затем оболочки карточек. */
export function createEditorPageContext(provider: EditorProvider): {
  page: EditorPageContext
  release(): void
} {
  const listeners = new AbortController()
  const cardShells = createClipCardShellHost(provider.session)
  const late: LatePage = { api: null }
  const page: EditorPageContext = {
    provider,
    run: { snapshot: provider.runSnapshot, flags: createRunFlags() },
    view: { session: provider.session, cardShells, signal: listeners.signal },
    cards: createEditorPageCards(late),
    late,
  }
  return {
    page,
    release() {
      listeners.abort()
      cardShells.disposeOwned()
    },
  }
}
