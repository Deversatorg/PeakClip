import { loadAccount } from '../../useAccount.js'
import { loadTitleStyleMeta } from '../../titleStyle.js'
import { ownerTag } from '../../shared/storage/runMark'
import { peakChartStore, type PeakClipPort } from '../clips/peakChartStore'
import { batchBurnStore } from './batchBurnStore'
import { bindEditorPageCommands } from './editorPageCommands'
import { createEditorPageHistory } from './editorPageHistory'
import { createEditorPageManage } from './editorPageManage'
import { createRenderResults } from './renderResults'
import { titleStyleMetaStore } from './titleStyleMetaStore'
import type { EditorPageContext } from './editorPageContext'
import type { EditorPageEffectPorts } from './editorPageEffects'
import type { ResultsPort } from './editorResultChannel'
import type { EditorRuntime } from './editorRuntime'

/* Проводка страницы редактора (порция 6.6г-г2). Преемник initLegacy из
   legacy.js: экземпляры уже собраны в контексте (editorPageContext), здесь —
   то, что связывает их между собой и со страницей, в прежнем порядке:
   метаданные заголовка, управление набором и раскладка результатов, команды
   окна и набора, порты графика и пакетного прожига, смена аккаунта, открытие
   из истории и поздние слоты для портов, собранных раньше своих адресатов. */

type Card = HTMLElement
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Loose = any

export interface EditorPageWiring {
  openRunForEditing: EditorRuntime['openRunForEditing']
  results: ResultsPort
  effects: EditorPageEffectPorts
  dispose(): void
}

export function wireEditorPage(page: EditorPageContext): EditorPageWiring {
  const { text, resultsView: view, cards } = page
  const { cardPage, cardResults, decor, color } = cards
  const { runResults, exportActions, stage, editorOperations } = page.actions
  const { clipDeletes, clipExtension, titleBurn } = editorOperations
  const runSnapshot = page.run.snapshot
  const { currentTr, t, tk } = text
  const $ = (id: string) => document.getElementById(id)
  const openStage = (key: string | null | undefined) => stage.open(key as string)
  // Флаг читается один раз при сборке страницы, как и раньше.
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches

  /* Умолчания и границы ручек оформления заголовка. Если сервер не ответил,
     карточки просто останутся без ручек — название и прожиг работают и так.
     Панели карточки подписаны на titleStyleMetaStore: пока грузится — молчат,
     не загрузилось — панель заголовка объясняет это сама. */
  titleStyleMetaStore.begin()
  const titleMetaReady = loadTitleStyleMeta().then((meta: object | null) => {
    if (page.view.signal.aborted) return
    titleStyleMetaStore.set(meta)
    if (meta && runSnapshot.clips.length && $('clipsList')?.querySelector('.clip')) {
      // Карточки могли прийти, пока метаданные грузились: дополняем состояние
      // правки, не меняя видео и не теряя локальных правок.
      renderClips(runSnapshot.clips, runSnapshot.partial)
      document.querySelectorAll<Card>('#clipsList .clip').forEach(card => color.applyPreview(card))
    }
  })

  // Правила набора, удаление, дорезка и моменты (editorPageManage), затем
  // раскладка ответа прогона (renderResults).
  const managePage = createEditorPageManage(page, {
    element: $, currentTr, t, tk,
    stageCard: key => cards.stageCard(key),
    // Как прежний renderClips(clips, partial, follow = null): partial — как есть.
    renderClips: (clips, partial, follow) => renderClips(clips as Loose, partial as Loose, follow ?? null),
    openStage,
  })
  const renderResults = createRenderResults(page, {
    renderVerdict: view.renderVerdict, pendingTiles: managePage.pendingTiles, syncManage: managePage.syncManage,
  })
  function renderClips(clips: Parameters<typeof renderResults>[0], partial: boolean, follow: string | null = null) {
    return renderResults(clips, partial, follow)
  }

  // React-кнопки окна и набора привязаны к странице до её снятия.
  const stopPageCommands = bindEditorPageCommands(page, {
    stageCard: key => cards.stageCard(key),
    remove: managePage.requestClipDelete,
    replace: serverKey => { void managePage.requestClipReplace(serverKey) },
    add: button => { void managePage.requestClipAdd(button) },
    toggleMoments: managePage.toggleMoments,
  })

  // «Вшить во все клипы» в шапке колоды — React (BurnAllButton): подтверждённый
  // щелчок запускает тот же пакет, что и меню карточки.
  const batchBurnPort = { burnAll: () => exportActions.burnAllCards(currentTr(), null) }
  batchBurnStore.setPort(batchBurnPort)

  // Номер момента на графике (React, PeaksIsland) открывает клип через этот порт.
  const peakClipPort: PeakClipPort = {
    hasClip: moment => !!view.momentCard(moment),
    openClip: moment => {
      const card = view.momentCard(moment)
      if (card) openStage(card.dataset.clipKey)
    },
  }
  peakChartStore.setPort(peakClipPort)

  /* Человек вышел или вошёл другой: отложенные удаления прежнего владельца
     не доходят от имени нового. Тот же человек после истёкшей сессии — не
     смена. Слушатель снимает page.view.signal. */
  const deleteAccountHandler = (event: Event) => managePage.setDeleteOwner(
    ownerTag((event as CustomEvent).detail ? (event as CustomEvent).detail.account : null) as Loose)
  window.addEventListener('peakclip:account', deleteAccountHandler, { signal: page.view.signal })
  loadAccount().then((account: unknown) => clipDeletes.knowOwner(ownerTag(account as Loose) as Loose))

  /* Правка клипа из истории: прогон ложится в стопку окна, и нужный клип
     открывается — человек остаётся на странице истории. */
  const historyOpen = createEditorPageHistory(page, {
    titleMetaReady: () => titleMetaReady,
    signIn: view.askToSignIn,
    banner: (key, fallback) => view.showBanner(tk(key, fallback)),
    // Прежний вызов renderClips(clips) — без partial.
    renderClips: clips => renderClips(clips as Loose, undefined as Loose),
    openStage,
    stageCard: key => cards.stageCard(key),
    openDecorTab: (card, tab) => decor.openTab(card, tab),
    firstUnbakedTab: card => decor.firstUnbakedTab(card) as string,
    currentTr,
  })

  const burnSingleCard = (card: Card, tr: Record<string, string>) => titleBurn.burn(card, tr)

  // Поздние слоты: порты действий карточки и страницы собраны раньше своих
  // адресатов и обращаются к ним только после сборки.
  page.late.api = {
    twinCards: card => cardPage.twinCards(card),
    withCard: (key, act) => cardPage.withCard(key, act),
    burnSingleCard,
    reducedMotion: () => reducedMotion,
    syncManage: managePage.syncManage,
    closeMoments: managePage.closeMoments,
  }
  page.late.actions = {
    resetResultsView: view.resetResultsView, discardRunCards: view.discardRunCards,
    renderClips: (clips, partial) => renderClips(clips as Loose, partial),
    settleRun: managePage.settleRun, renderPlot: view.renderPlot,
    showBanner: view.showBanner, tk, stopMusic: () => cards.music.stopMusic(),
    stageCard: cards.stageCard, stageLabel: cards.stageLabel, applySubtitlePreview: cards.applySubtitlePreview,
    subtitlePreviewClose: () => cards.subtitlePreview.close(), tabOpened: cards.tabOpened,
    syncOpsMarks: managePage.syncOpsMarks, closeDownloadMenu: card => decor.closeMenu(card as Card),
    clipFileLinks: cards.clipFileLinks, clipTitle: cards.clipTitle,
    unbakedDecor: card => decor.unbaked(card), unbakedCards: () => decor.unbakedCards(),
    burnSingleCard: burnSingleCard as Loose, t, currentTr,
    showClipToast: managePage.showClipToast as Loose, deleteRefusalText: managePage.deleteRefusalText,
    askToSignIn: view.askToSignIn,
    logAt: () => 0,
    applyRunUpdate: managePage.applyRunUpdate as Loose, clipOpsRefusal: managePage.clipOpsRefusal as Loose,
    renderMomentList: managePage.renderMomentList, momentListView: managePage.momentListView,
    requestClipReplace: managePage.requestClipReplace as Loose, requestClipOps: managePage.requestClipOps as Loose,
    pickMoment: managePage.pickMoment,
    recoverClipUrl: cardResults.recoverClipUrl, twinCards: card => cardPage.twinCards(card),
    waitForRender: cards.waitForRender, titleStyleForBurn: key => cardPage.titleStyleForBurn(key as string),
    clipTitleProfile: cards.clipTitleProfile, musicForBurn: card => cards.music.musicForBurn(card),
    footageForBurn: cards.footageForBurn, subtitlesForBurn: card => cards.subtitles.forBurn(card),
    setDownloadBusy: (card, busy) => decor.setBusy(card, busy), applyBurnResult: cardResults.applyBurnResult as Loose,
    sessionExpired: view.sessionExpired, restoreVersionColorGrade: cardResults.restoreVersionColorGrade,
    applyFramingResult: cardResults.applyFramingResult,
  }

  // Канал результатов привязывает вход страницы (editorPage), когда сборка
  // закончена: накопленные ответы прогона раскладываются прямо при привязке.
  return {
    openRunForEditing: historyOpen.open,
    results: {
      reset: expect => runResults.reset(expect as Loose),
      snapshot: (jobId, data) => runResults.snapshot(jobId, data as Loose),
      settle: (jobId, data) => runResults.settle(jobId, data as Loose),
    },
    effects: {
      reducedMotion,
      serviceMode: enabled => { managePage.setServiceMode(enabled) },
      syncManage: managePage.syncManage,
      syncStage: () => stage.sync(),
      syncCta: target => decor.syncSoon(target as Loose),
      startDownload: link => exportActions.startDownload(link),
    },
    dispose() {
      cards.music.dispose()
      stage.dispose()
      page.actions.momentsPanel.dispose()
      // Сохранение оценки на сервере продолжается, но его поздний ответ не
      // должен помечать карточку следующей страницы с тем же кандидатом.
      page.actions.clipRatings.reset()
      clipDeletes.dispose()
      titleBurn.dispose()
      exportActions.dispose()
      managePage.disposeToasts()
      // Опрос дорезки принадлежит странице, а не окну; при переходе новая
      // страница может начать свой опрос до позднего снятия старой.
      clipExtension.dispose()
      historyOpen.dispose()
      stopPageCommands()
      // Хранилища общие для всех страниц: снятая не должна отвечать за кнопки
      // следующей. Порт снимается, только если он всё ещё этой страницы.
      batchBurnStore.releasePort(batchBurnPort)
      peakChartStore.releasePort(peakClipPort)
      // Слушатели страницы и оболочки карточек снимает editorPage (release).
    },
  }
}
