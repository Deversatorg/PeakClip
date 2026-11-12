import { createRunFlags, type RunFlagsStore } from '../clips/runFlags'
import { createClipCardShellHost } from './clipCardShellHost.jsx'
import type { EditorProvider } from './editorProvider'
import {
  createEditorCardPage, createEditorPageCards, type EditorCardPage, type EditorPageCards, type LatePage,
} from './editorPageCards'
import { createEditorPageActions, type EditorPageActions, type LateActionPage } from './editorPageActions'
import { createPageText, type PageText } from './editorPageText'
import { createEditorPageView, type EditorPageView } from './editorPageView'
import { createEditorCardResults, type EditorCardResults } from './editorPageCardResults'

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
  /** Действия карточки: оформление и текст названия, субтитры (6.6г-а2),
      цвет, музыка, вставка, оформление против файла и модель карточки (6.6г-а3). */
  readonly cards: EditorPageCards & { readonly cardPage: EditorCardPage; readonly cardResults: EditorCardResults }
  /** Долгие операции, окно, результаты, экспорт, оценки, моменты и версии. */
  readonly actions: EditorPageActions
  /** Словарь страницы (6.6г-г1). */
  readonly text: PageText
  /** Вид результатов: плашка, итог, график, сброс экрана (6.6г-г1). */
  readonly resultsView: EditorPageView
  /** Функции страницы из legacy.js для портов действий; страница кладёт их
      сама до привязки канала результатов (6.6г-а2, уйдёт в 6.6г-б). */
  readonly late: LatePage & LateActionPage
}

/** Контекст и его снятие: слушатели страницы, затем оболочки карточек. */
export function createEditorPageContext(provider: EditorProvider): {
  page: EditorPageContext
  release(): void
} {
  const listeners = new AbortController()
  const cardShells = createClipCardShellHost(provider.session)
  const late: LatePage & LateActionPage = { api: null, actions: null }
  // Порядок: действия карточки, действия страницы, затем модель карточки —
  // ей нужны оценки, версии и экспорт. При создании никто порты не зовёт.
  // Словари языков — window.translations (i18n), один раз при сборке, как раньше.
  const translations = typeof window !== 'undefined' ? (window as { translations?: Record<string, Record<string, string>> }).translations : undefined
  const text = createPageText(translations ?? {})
  const flags = createRunFlags()
  const cardActions = createEditorPageCards(provider, late, text)
  const actions = createEditorPageActions(provider, late, cardActions)
  const cardPage = createEditorCardPage(provider, text, cardActions, actions)
  const cardResults = createEditorCardResults({ text, cardShells, cards: cardActions, cardPage, actions })
  const cards = { ...cardActions, cardPage, cardResults }
  const resultsView = createEditorPageView({ provider, late, text, flags, cardShells, cards: cardActions, cardPage, actions })
  const page: EditorPageContext = {
    provider,
    run: { snapshot: provider.runSnapshot, flags },
    view: { session: provider.session, cardShells, signal: listeners.signal },
    cards,
    actions,
    text,
    resultsView,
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
