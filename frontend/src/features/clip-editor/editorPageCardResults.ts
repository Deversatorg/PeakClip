import { isNonEmptyString, isValidClipUrl, mediaUrl } from '../../shared/api/clipUrls'
import { clipStore as CLIP_STORE, storedClipUrl, storeClipData as storeClipDataOf } from '../clips/clipStore'
import { applyBurnResultToCard } from './burnResultActions.js'
import { clipFileLinksStore } from './clipFileLinksStore'
import { recoverClipUrlPage, storeClipDataPage } from './clipLinksPage'
import { applyClipMediaResult } from './clipMediaResult'
import { exportUiStore } from './exportUiStore'
import { applyFrameResult } from './framePageActions'
import { restoreStore } from './restoreStore'
import { burnedSubtitles } from './subtitleModel'
import { subtitleSelectionStore } from './subtitleSelectionStore'
import { syncCardRestore } from './versionPageActions'
import type { CardShellHost } from './editorPageContext'
import type { EditorCardPage, EditorPageCards } from './editorPageCards'
import type { EditorPageActions } from './editorPageActions'
import type { PageText, Tr } from './editorPageText'

/* Что ложится на карточку после ответа сервера (порция 6.6г-г2; раньше —
   функции legacy.js с теми же именами): итог прожига и перекадрирования,
   восстановленная версия, «Вернуть исходное видео» и починка ссылки на файл
   по сохранённым данным прогона. */

type Card = HTMLElement
type Data = Record<string, unknown>
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Loose = any

export function createEditorCardResults(deps: {
  text: PageText
  cardShells: CardShellHost
  cards: EditorPageCards
  cardPage: EditorCardPage
  actions: EditorPageActions
}) {
  const { text, cardShells, cards, cardPage, actions } = deps
  const { runResults } = actions
  const { framingActions } = actions.editorOperations

  /* Данные клипа прогона на случай, если ссылка карточки потеряется: запись
     идёт под прогоном, под которым клип пришёл, иначе — под прогоном страницы. */
  function storeClipData(clip: unknown, index: number, runId = ''): void {
    storeClipDataPage(clip, index, runId, CLIP_STORE, runResults.runId || '', mediaUrl, storeClipDataOf)
  }

  /* Ссылка на файл карточки, если в поле её нет: карточки пары, затем данные
     прогона, сохранённые при раскладке (clipStore). */
  function recoverClipUrl(card: Card): string | null {
    return recoverClipUrlPage(card, {
      links: clipFileLinksStore,
      update: cards.updateClipFileLinks,
      read: cards.clipFileLinks,
      twins: cardPage.twinCards,
      store: CLIP_STORE,
      runId: () => runResults.runId || '',
      storedClipUrl,
      validUrl: isValidClipUrl,
    } as Loose)
  }

  /* «Вернуть исходное видео» видна, когда у клипа есть исходник v1 и активна
     другая версия (restoreStore, RestoreButton). */
  function syncRestore(card: Card, data: Data): void {
    syncCardRestore(restoreStore, card, data)
  }

  /* Выбранный MP4 задаёт нейтральную точку живого превью цвета: восстановить
     его цветокор до того, как applyBurnResult запомнит вшитое. */
  function restoreVersionColorGrade(card: Card, data: Data): void {
    cards.color.restoreVersion(card, data as Loose)
  }

  function applyFramingResult(card: Card, data: Data, title: string, tr: Tr): void {
    applyFrameResult(framingActions, card, data, title, tr)
  }

  /* Разложить итог прожига по одной карточке: ссылки, кадр в плеере, поле.
     Применять это нужно и ко второй карточке того же момента — файл один. */
  function applyBurnResult(card: Card, data: Data, newTitle: string, tr: Tr): unknown {
    return applyBurnResultToCard(card, data, newTitle, tr, {
      updateClipFileLinks: cards.updateClipFileLinks, isNonEmptyString,
      clipTitle: cards.clipTitle, setClipTitle: cards.setClipTitle,
      isValidClipUrl, recoverClipUrl,
      syncTileTitle: cards.syncTileTitle, unmarkTileBurned: cards.unmarkTileBurned,
      markTileBurned: cards.markTileBurned,
      setClipVersions: cards.setClipVersions, syncRestore, applyClipMediaResult,
      applyColorPreview: cards.color.applyPreview,
      setCardMediaView: cardShells.setMediaView,
      settleFootage: (target: Card, result: Data) => cards.footageFiles.settle(target, result as Loose),
      clearClipPicks: cards.clearClipPicks, burnedSubtitles, subtitleStates: subtitleSelectionStore,
      markBaked: cards.decor.markBaked, exportUiStore, syncExportDetails: cards.decor.syncDetails,
      t: text.t,
    })
  }

  return { storeClipData, recoverClipUrl, syncRestore, restoreVersionColorGrade, applyFramingResult, applyBurnResult }
}

export type EditorCardResults = ReturnType<typeof createEditorCardResults>
