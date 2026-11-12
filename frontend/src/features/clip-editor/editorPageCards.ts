import { defaultsFor, pickStyle, recallStyle, rememberStyle } from '../../titleStyle.js'
import { subtitleNoteStore } from './subtitleNoteStore'
import { subtitleSelectionStore } from './subtitleSelectionStore'
import { createSubtitleCardActions } from './subtitleCardActions'
import { titleOverlayViewStore } from './titleOverlayViewStore'
import { titleStyleMetaStore } from './titleStyleMetaStore'
import { createTitleStyleActions } from './titleStyleActions'
import type { TitleValues } from './titleStyleStore'
import { titleStyleStore } from './titleStyleStore'
import { createTitleTextActions } from './titleTextActions'

/* Действия карточки, которые собирает страница (порция 6.6г-а2). Раньше их
   создавал initLegacy; теперь — вход страницы, до legacy.js, а legacy.js
   берёт готовые из контекста (page.cards).

   Часть портов ещё зовёт функции страницы, которые живут в legacy.js
   (пара карточек, кнопка «Скачать», прожиг…). Их страница отдаёт объектом
   LegacyPageApi до привязки канала результатов; раньше обращение — ошибка,
   а не молчание: smoke-тест старта (editorPage.test) это и проверяет.
   Ссылки исчезнут, когда функции уедут из legacy.js (6.6г-б). */

type Card = HTMLElement
type Tr = Record<string, string>

/** Функции страницы из legacy.js, которые пока нужны портам действий карточки. */
export interface LegacyPageApi {
  twinCards(card: Card): Card[]
  syncDownloadCta(card: Card): void
  clipTitleProfile(card: Card): string | null | undefined
  clipTitle(card: Card): string
  setClipTitle(card: Card, text: string): void
  syncTileTitle(card: Card): void
  burnSingleCard(card: Card, tr: Tr): void
  stageCard(key: string): Card | null
  applySubtitlePreview(card: Card): void
  currentTr(): Tr
  t(tr: Tr, key: string, fallback: string): string
}

/** Где порты находят функции страницы: страница кладёт их сюда сама. */
export interface LatePage {
  api: LegacyPageApi | null
}

function pageApi(late: LatePage): LegacyPageApi {
  if (!late.api) throw new Error('Страница редактора ещё собирается: функции legacy.js недоступны')
  return late.api
}

export function createEditorPageCards(late: LatePage) {
  const page = () => pageApi(late)

  /* Оформление заголовка карточки: снимок, правка, пресет, сброс, вшитое в
     версию — titleStyleActions (6.4а). Метаданные стилей — titleStyleMetaStore:
     его значение страница ставит вместе со своим (loadTitleStyleMeta). */
  const titleStyle = createTitleStyleActions<Card>({
    styles: titleStyleStore,
    defaults: styleId => defaultsFor(titleStyleMetaStore.getSnapshot(), styleId),
    profile: card => page().clipTitleProfile(card),
    recall: () => recallStyle(),
    remember: values => rememberStyle(values),
    // pickStyle отдаёт null на пустом входе; разворот null в снимке — пустое, как раньше.
    pick: style => pickStyle(style) as TitleValues,
    cards: () => document.querySelectorAll<Card>('.clip'),
    twins: card => page().twinCards(card),
    showOverlay: key => titleOverlayViewStore.setHidden(key, false),
    syncCta: card => page().syncDownloadCta(card),
  })

  // Ввод и Enter в поле названия — titleTextActions (6.4б).
  const titleText = createTitleTextActions({
    twins: card => page().twinCards(card),
    title: card => page().clipTitle(card),
    setTitle: (card, text) => page().setClipTitle(card, text),
    syncCta: card => page().syncDownloadCta(card),
    showOverlay: key => titleOverlayViewStore.setHidden(key, false),
    syncTile: card => page().syncTileTitle(card),
    reveal: card => titleStyle.reveal(card),
    burn: card => page().burnSingleCard(card, page().currentTr()),
    appliedText: () => page().t(page().currentTr(), 'js_title_applied',
      'Название обновлено в превью. «Вшить и скачать» запишет его в файл, Ctrl+Enter — только вшить.'),
  })

  // Субтитры карточки: подпись окна, выбор пары, блок прожига — subtitleCardActions (6.4д).
  const subtitles = createSubtitleCardActions({
    states: subtitleSelectionStore,
    notes: subtitleNoteStore,
    openCard: key => page().stageCard(key),
    twins: card => page().twinCards(card),
    syncCta: card => page().syncDownloadCta(card),
    preview: card => page().applySubtitlePreview(card),
  })

  return { titleStyle, titleText, subtitles }
}

export type EditorPageCards = ReturnType<typeof createEditorPageCards>
