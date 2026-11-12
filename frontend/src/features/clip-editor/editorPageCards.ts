import { colorDefaults, pickColorGrade } from '../../colorGrade'
import { deleteFootageItem, prepareFootageItem } from '../../shared/api/footageRequests'
import { isValidClipUrl } from '../../shared/api/clipUrls'
import { PREVIEW_SECONDS } from '../../shared/media/musicLane'
import { defaultsFor, pickStyle, recallStyle, rememberStyle } from '../../titleStyle.js'
import { createClipCardPageActions } from './clipCardPageActions'
import { createClipTabClear } from './clipTabClear'
import { colorGradeStore } from './colorGradeStore'
import { createColorPageActions } from './colorPageActions'
import { createDecorActions } from './decorActions'
import { DecorBaselineStore } from './decorModel'
import type { EditorPageActions } from './editorPageActions'
import type { EditorProvider } from './editorProvider'
import { exportUiStore } from './exportUiStore'
import { FootageCatalogController } from './footageCatalogController'
import { createFootageFileActions } from './footageFileActions'
import { createFootageMediaActions } from './footageMediaActions.js'
import { createFootagePickActions } from './footagePickActions'
import { footageSelectionStore } from './footageSelectionStore'
import { laneReady, musicFragment } from './musicLanePage.js'
import { createMusicPageActions } from './musicPageActions.js'
import { musicPicks } from './musicPickStore'
import { subtitleNoteStore } from './subtitleNoteStore'
import { subtitleSelectionStore } from './subtitleSelectionStore'
import { createSubtitleCardActions } from './subtitleCardActions'
import { titleOverlayViewStore } from './titleOverlayViewStore'
import { titleStyleMetaStore } from './titleStyleMetaStore'
import { createTitleStyleActions } from './titleStyleActions'
import type { TitleValues } from './titleStyleStore'
import { titleStyleStore } from './titleStyleStore'
import { createTitleTextActions } from './titleTextActions'
import * as versionStore from './versionStore'
import { subPositionLabel, subStyleLabel } from './tabSummary'
import { colorPreviewStore } from './colorPreviewStore'

/* Действия карточки, которые собирает страница (порции 6.6г-а2 и 6.6г-а3).
   Раньше их создавал initLegacy; теперь — вход страницы, до legacy.js, а
   legacy.js берёт готовые из контекста (page.cards).

   Часть портов ещё зовёт функции страницы, которые живут в legacy.js
   (пара карточек, прожиг, вкладки…). Их страница отдаёт объектом
   LegacyPageApi до привязки канала результатов; раньше обращение — ошибка,
   а не молчание: smoke-тест старта (editorPage.test) это и проверяет.
   Ссылки исчезнут, когда функции уедут из legacy.js (6.6г-б).

   Где прежняя функция legacy.js была однострочной обёрткой над экземпляром
   отсюда (syncDownloadCta → decor.syncCta, applyColorPreview →
   color.applyPreview…), порт зовёт экземпляр прямо. */

type Card = HTMLElement
type Tr = Record<string, string>
type Loose = any // eslint-disable-line @typescript-eslint/no-explicit-any

/** Функции страницы из legacy.js, которые пока нужны портам действий карточки. */
export interface LegacyPageApi {
  twinCards(card: Card): Card[]
  syncDownloadCta(card: Card): void
  clipTitleProfile(card: Card): string | null | undefined
  clipTitle(card: Card): string
  setClipTitle(card: Card, text: string): void
  syncTileTitle(card: Card): void
  burnSingleCard(card: Card, tr: Tr): void
  stageCard(key: string | null | undefined): Card | null
  applySubtitlePreview(card: Card): void
  currentTr(): Tr
  t(tr: Tr, key: string, fallback: string): string
  // 6.6г-а3: музыка, вставка, оформление против файла, модель карточки.
  withCard(key: string, act: (card: Card) => void): void
  clipFileLinks(card: Card): { wideUrl?: string; verticalUrl?: string } | null
  storeFootage(card: Card): void
  footageForBurn(card: Card): unknown
  restoreFootageState(domKey: string, runId: string, candidate: unknown): void
  framingState(domKey: string, c?: unknown): unknown
  versionStrip(domKey: string, c: unknown, tr?: Tr): void
  sayIn(tr: Tr): (key: string, fallback: string) => string
  switchCardVersion(card: Card, verId: string, tr: Tr): unknown
  titleStyleMeta(): unknown
  reducedMotion(): boolean
}

/** Где порты находят функции страницы: страница кладёт их сюда сама. */
export interface LatePage {
  api: LegacyPageApi | null
}

function pageApi(late: LatePage): LegacyPageApi {
  if (!late.api) throw new Error('Страница редактора ещё собирается: функции legacy.js недоступны')
  return late.api
}

/* Чарт, поиск и превью Deezer — только в локальном режиме (P13, из
   production-v1.0). Публичная сборка должна ставить
   VITE_MUSIC_TRENDS_ENABLED=false и PEAKCLIP_MUSIC_TRENDS=false: вкладки нет,
   сохранённый выбор не поднимается, серверные маршруты закрыты. В M оба флага
   по умолчанию включены; настройки развёртывания придут при слиянии с P. */
export const MUSIC_TRENDS_ENABLED = import.meta.env.VITE_MUSIC_TRENDS_ENABLED !== 'false'

function fetchJson(url: string): Promise<Loose> {
  return fetch(url).then(r => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
}

export function createEditorPageCards(provider: EditorProvider, late: LatePage) {
  const page = () => pageApi(late)
  const session = provider.session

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

  /* Цветокор карточки и пары — colorPageActions (6.5а). Метаданные стилей —
     те, что страница уже получила сама (до ответа — null), как раньше. */
  const color = createColorPageActions({
    grades: colorGradeStore,
    previewStore: colorPreviewStore,
    metadata: () => page().titleStyleMeta(),
    twins: card => page().twinCards(card),
    preview: card => color.applyPreview(card),
    syncDownload: card => decor.syncCta(card),
  })

  // Музыка карточки: каталог, выбор, плеер, прожиг — musicPageActions (6.5в).
  const music = createMusicPageActions({
    stageCard: (key: string) => page().stageCard(key),
    withCard: (key: string, act: (card: Card) => void) => page().withCard(key, act),
    syncDownloadCta: (card: Card) => decor.syncCta(card),
    currentTr: () => page().currentTr(),
    t: (tr: Tr, key: string, fallback: string) => page().t(tr, key, fallback),
    fetchJson,
    MUSIC_TRENDS_ENABLED, musicFragment, laneReady, previewSeconds: PREVIEW_SECONDS,
    getStorage: () => localStorage,
    copyName: (text: string) => navigator.clipboard.writeText(text),
  })

  // Библиотека вставок: один запрос на страницу, состояние сетки по карточке.
  const footageCatalog = new FootageCatalogController({
    fetchCatalog: () => fetchJson('/api/footage'),
    onLoaded: key => {
      const card = page().stageCard(key)
      if (footagePicks.shown(card)) footagePicks.sync(card as Card)
    },
  })
  const footageState = (key: string) => footageSelectionStore.ensure(key)
  /* Выбор вставки: ролик, раскладка, свой ролик, статус и сетка библиотеки —
     footagePickActions (6.5б). Подготовка, удаление и память выбора — порты. */
  const footagePicks = createFootagePickActions({
    store: footageSelectionStore,
    catalog: footageCatalog,
    state: key => footageState(key),
    loadCatalog: fresh => footageCatalog.loadCatalog(fresh),
    openCard: key => page().stageCard(key),
    save: card => page().storeFootage(card),
    syncCta: card => decor.syncCta(card),
    preview: card => footageMedia.applyPreview(card),
    prepare: card => { footageFiles.prepare(card) },
  })
  // Подготовка и удаление ролика, вшитое после прожига, чистый мастер —
  // footageFileActions (6.5б-2).
  const footageFiles = createFootageFileActions({
    store: footageSelectionStore,
    state: key => footageState(key),
    loadCatalog: fresh => footageCatalog.loadCatalog(fresh),
    save: card => page().storeFootage(card),
    commit: card => footagePicks.commit(card),
    sync: card => footagePicks.sync(card),
    preview: card => footageMedia.applyPreview(card),
    colorPreview: card => color.applyPreview(card),
    setStatus: (card, text, kind) => footagePicks.setStatus(card, text, kind),
    setAddStatus: (card, text, kind) => footagePicks.setAddStatus(card, text, kind),
    fillGrid: card => footagePicks.fillGrid(card),
    cards: () => document.querySelectorAll<Card>('.clip'),
    prepareItem: id => prepareFootageItem(id),
    deleteItem: id => deleteFootageItem(id),
    fileLinks: card => page().clipFileLinks(card),
    validUrl: url => isValidClipUrl(url),
    activeVersion: key => versionStore.getSnapshot(key)?.activeVersion as string | null | undefined,
    language: () => page().currentTr(),
    t: (tr, key, fallback) => page().t(tr as Tr, key, fallback),
  })
  // Холст вставки и его плеер — ClipMedia; здесь — чистый источник и превью.
  const footageMedia = createFootageMediaActions({
    cleanSourceUrl: (card: Card, player: HTMLVideoElement) => footageFiles.cleanSourceUrl(card, player),
    applyColorPreview: (card: Card) => color.applyPreview(card),
    applySubtitlePreview: (card: Card) => page().applySubtitlePreview(card),
    prepareFootage: (card: Card) => footageFiles.prepare(card),
  })

  /* Оформление против файла, «Скачать» и подпись под ним, занятость кнопки,
     меню — decorActions (6.4г). Что вшито в файл — bakedDecor. */
  const bakedDecor = new DecorBaselineStore()
  const decor = createDecorActions({
    baselines: bakedDecor,
    exportUi: exportUiStore,
    colorGrade: key => pickColorGrade(colorGradeStore.get(key)),
    subtitles: key => subtitleSelectionStore.get(key),
    musicPick: key => musicPicks.get(key) as Loose,
    musicBurns: () => music.burnFlag(),
    title: card => page().clipTitle(card),
    titleOff: key => titleStyleStore.isOff(key),
    titleStyle: key => pickStyle(titleStyleStore.get(key)),
    profile: card => page().clipTitleProfile(card),
    footage: card => page().footageForBurn(card),
    versions: key => versionStore.getSnapshot(key) as Loose,
    fileLinks: card => page().clipFileLinks(card),
    isOpen: key => key === session.getSnapshot().selectedKey,
    previewSubtitles: card => page().applySubtitlePreview(card),
    cards: () => document.querySelectorAll<Card>('#clipsList .clip'),
    twins: card => page().twinCards(card),
    selectTab: tab => session.selectTab(tab),
    tabOpened: (card, tab) => tabOpened(card, tab),
    reducedMotion: () => page().reducedMotion(),
    frame: fn => requestAnimationFrame(fn),
    language: () => page().currentTr(),
    t: (tr, key, fallback) => page().t(tr as Tr, key, fallback),
    subStyleName: (tr, style) => subStyleName(tr as Tr, style),
    subPositionName: (tr, position) => subPositionName(tr as Tr, position),
  })

  /* Крестик на кнопке вкладки: убрать функцию из видео — clipTabClear. Те же
     действия, что у «Убрать заголовок», выключателя субтитров, «Сбросить
     цветокор», снятия трека и «Убрать вставку» в панелях. Решения, общие у
     пары карточек одного момента (заголовок, субтитры, цвет), — к обеим. */
  const clipTabClear = createClipTabClear({
    twinCards: card => page().twinCards(card),
    titleStyles: titleStyleStore,
    subtitleStates: subtitleSelectionStore,
    storeSubtitleState: (card, state) => subtitles.store(card, state),
    applySubtitlePreview: card => page().applySubtitlePreview(card),
    colorGrades: colorGradeStore,
    colorDefaults: () => colorDefaults(page().titleStyleMeta()),
    syncTwinColor: (card, values) => color.syncTwins(card, values as Loose),
    applyColorPreview: card => color.applyPreview(card),
    isMusicPlaying: card => music.musicPlay.card === card,
    stopMusic: () => music.stopMusic(),
    saveMusicPick: (card, pick) => music.saveMusicPick(card, pick),
    syncMusicPick: card => music.syncMusicPick(card),
    footageSelectionStore,
    commitFootage: card => footagePicks.commit(card),
    syncFootagePick: card => footagePicks.sync(card),
    syncDownloadCta: card => decor.syncCta(card),
  })

  /* Подписи стиля и положения субтитров — tabSummary; словарь страницы. */
  function subStyleName(tr: Tr, style: string): string {
    return subStyleLabel(page().sayIn(tr), style)
  }
  function subPositionName(tr: Tr, position: string): string {
    return subPositionLabel(page().sayIn(tr), position)
  }

  /* Вкладка открыта (null — все свёрнуты): списки панели грузятся по открытию.
     Чарт — только когда «Музыку» открыли: большинство клипов скачивают без
     неё, и ходить за списком на каждое окно незачем. Библиотека вставок — так же. */
  function tabOpened(card: Card | null, tab: string | null): void {
    if (!card) return
    if (tab === 'music') music.fillMusicList(card)
    if (tab === 'footage') footagePicks.fillGrid(card)
  }

  /* Щелчок по кнопке вкладки: открыть, повторный — свернуть. Панели прячет и
     показывает React по editorSession. */
  function selectClipTab(domKey: string, tab: string): void {
    session.toggleTab(tab)
    tabOpened(page().stageCard(domKey), session.getSnapshot().tab)
  }

  return {
    titleStyle, titleText, subtitles, color, music,
    footageCatalog, footagePicks, footageFiles, footageMedia, bakedDecor, decor,
    clipTabClear, subStyleName, subPositionName, tabOpened, selectClipTab,
  }
}

export type EditorPageCards = ReturnType<typeof createEditorPageCards>

/* Модель карточки для оболочки React — clipCardPageActions. Собирается после
   действий страницы (6.6г-а3): ей нужны оценки, версии и экспорт. */
export function createEditorCardPage(
  provider: EditorProvider, late: LatePage, cards: EditorPageCards, actions: EditorPageActions,
) {
  const page = () => pageApi(late)
  const { framingActions } = actions.editorOperations
  const cardPage = createClipCardPageActions({
    titleStyleActions: cards.titleStyle,
    colorGradeState: (domKey: string, initial: unknown = null) => cards.color.state(domKey, initial as Loose),
    runId: () => actions.runResults.runId,
    musicEnabled: () => MUSIC_TRENDS_ENABLED,
    restoreMusicPick: cards.music.restoreMusicPick,
    restoreFootageState: (domKey: string, runId: string, candidate: unknown) =>
      page().restoreFootageState(domKey, runId, candidate),
    framingState: (domKey: string, c: unknown) => page().framingState(domKey, c),
    subtitleStates: subtitleSelectionStore,
    versionStrip: (domKey: string, c: unknown, tr: Tr) => page().versionStrip(domKey, c, tr),
    stageCard: (key: string) => page().stageCard(key),
    sayIn: (tr: Tr) => page().sayIn(tr),
    ratings: actions.clipRatings,
    selectClipTab: (domKey: string, tab: string) => cards.selectClipTab(domKey, tab),
    clipTabClear: () => cards.clipTabClear,
    versionActions: actions.versionActions,
    panelActions: () => panelActions,
    musicPort: () => cards.music.musicPort,
    footagePort: () => footagePort,
    currentTr: () => page().currentTr(),
    switchCardVersion: (card: Card, verId: string, tr: Tr) => page().switchCardVersion(card, verId, tr),
    handleFootageVideoError: (card: Card, video: HTMLVideoElement) => cards.footageMedia.handleVideoError(card, video),
    titleTextActions: cards.titleText,
    unbakedCards: () => cards.decor.unbakedCards(),
    exportActions: actions.exportActions,
    burnSingleCard: (card: Card, tr: Tr) => page().burnSingleCard(card, tr),
    syncDownloadCta: (card: Card) => cards.decor.syncCta(card),
    runSnapshot: provider.runSnapshot,
    t: (tr: Tr, key: string, fallback: string) => page().t(tr, key, fallback),
  })
  const withCard = (key: string, act: (card: Card) => void) => cardPage.withCard(key, act)

  /* Правки в панелях заголовка, цвета, кадра и субтитров (cardPanels, порции
     5.6.5а и 5.6.5б): панель знает ключ карточки, страница — что правка
     значит для пары карточек момента, вшитого и превью. */
  const panelActions = {
    titleChange: (key: string, change: Loose) => withCard(key, card => cards.titleStyle.change(card, change)),
    titleReturn: (key: string) => withCard(key, card => cardPage.returnTitle(card)),
    titleReset: (key: string) => withCard(key, card => cards.titleStyle.reset(card)),
    titlePreset: (key: string, values: Loose) => withCard(key, card => cards.titleStyle.preset(card, values)),
    colorChange: (key: string, name: string, value: Loose) => withCard(key, card => cards.color.change(card, name, value)),
    colorReset: (key: string) => withCard(key, card => cards.color.reset(card)),
    frameRerender: (key: string) => withCard(key, card => framingActions.rerender(card, page().currentTr())),
    subtitleChange: (key: string, change: Loose) => withCard(key, card => cards.subtitles.change(card, change)),
  }

  /* Вкладка «Вставка» карточки (footagePanels, порция 5.6.5г): панель знает
     ключ карточки, страница — подготовку ролика, память выбора и кадр. */
  const { footageCatalog, footagePicks, footageFiles } = cards
  const footagePort = {
    catalog: footageCatalog,
    release: (key: string) => footageCatalog.dispose(key),
    added: (key: string, item: Loose) => footagePicks.added(key, item),
    pick: (key: string, id: string) => withCard(key, card => footagePicks.pick(card, id)),
    remove: (key: string, id: string) => withCard(key, card => footageFiles.remove(card, id)),
    position: (key: string, position: Loose) => withCard(key, card => footagePicks.position(card, position)),
    value: (key: string, name: string, value: Loose) => withCard(key, card => footagePicks.value(card, name, value)),
    clear: (key: string) => withCard(key, card => footagePicks.clear(card)),
  }

  return cardPage
}

export type EditorCardPage = ReturnType<typeof createEditorCardPage>
