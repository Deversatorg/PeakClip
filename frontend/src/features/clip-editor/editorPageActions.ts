import { pickColorGrade } from '../../colorGrade'
import { devHeaders } from '../../quotaForm'
import { deleteClip, sendClipOps, CLIP_ADD_PATH } from '../../shared/api/clipOps'
import { isValidClipUrl } from '../../shared/api/clipUrls'
import { fetchJob } from '../../shared/api/jobs'
import { fetchMoments } from '../../shared/api/moments'
import { saveRating } from '../../shared/api/clipRatings'
import { restoreClipTitle } from '../../shared/api/restoreTitle'
import { submitRenderRequest } from '../../shared/api/renderRequest'
import { switchClipVersion } from '../../shared/api/versionSwitch'
import { clipServerKey } from '../clips/clipRules'
import { deckStore } from '../clips/deckStore'
import { createPageClipRatings } from '../clips/clipRatingsPage'
import { clearMomentsPanel, renderMomentsPanel } from '../clips/momentsHost.jsx'
import { createMomentsPanel } from '../clips/momentsPanelState'
import { peakChartStore } from '../clips/peakChartStore'
import { createRunResults, type RunReply, type RunResultsPorts } from '../run/runResults'
import { colorGradeStore } from './colorGradeStore'
import { createEditorOperations } from './editorOperations'
import { createExportActions } from './exportActions'
import { createFramePagePorts } from './framePageActions'
import * as framingStore from './framingStore'
import { placeClipToasts } from '../clips/toastHost.jsx'
import { restoreStore } from './restoreStore'
import { StageMedia } from './stageMedia'
import { createStageController } from './stageController'
import type { StageCard } from './stageController'
import { createTitleBurnPayload } from './titleBurnPayload'
import { createVersionPageActions } from './versionPageActions'
import * as versionStore from './versionStore'
import type { EditorPageCards } from './editorPageCards'
import type { EditorProvider } from './editorProvider'
import type { MomentsBox } from '../clips/momentsPanelState'

type Card = HTMLElement
type Tr = Record<string, string>
type Data = Record<string, unknown>

/** Функции, собранные позже действий страницы (вид результатов, управление
 * набором, раскладка): их кладёт проводка страницы (editorPageWiring). Порты
 * обращаются к ним только после сборки и до привязки накопленных результатов. */
export interface LateActionApi {
  resetResultsView(platform: string): void
  discardRunCards(): void
  renderClips(clips: Parameters<RunResultsPorts['renderClips']>[0], partial: boolean): void
  settleRun(data: RunReply): void
  renderPlot(url: string | null | undefined): void
  showBanner(text: string): void
  tk(key: string): string
  stopMusic(): void
  stageCard(key: string | null | undefined): Card | null
  stageLabel(card: Card): string
  applySubtitlePreview(card: Card): void
  subtitlePreviewClose(): void
  tabOpened(card: Card, tab: string | null): void
  syncOpsMarks(): void
  closeDownloadMenu(card: Card | null): void
  clipFileLinks(card: Card): { wideUrl?: string | null; verticalUrl?: string | null; subtitleUrl?: string | null } | null
  clipTitle(card: Card): string
  unbakedDecor(card: Card): unknown
  unbakedCards(): Card[]
  burnSingleCard(card: Card, tr: Tr): Promise<{ ok: boolean; error?: unknown }>
  t(tr: Tr, key: string, fallback: string): string
  currentTr(): Tr
  showClipToast(text: string, options?: { undoKey?: string; error?: boolean }): { remove(): void }
  deleteRefusalText(code: unknown): string
  askToSignIn(): void
  logAt(): number
  applyRunUpdate(data: unknown): void
  clipOpsRefusal(status: number, detail: unknown): string
  renderMomentList(list: unknown[]): void
  momentListView(list: unknown[]): unknown
  requestClipReplace(target: string, candidate?: string): Promise<unknown>
  requestClipOps(path: string, body: object): Promise<unknown>
  pickMoment(button: { closest(selector: string): unknown }, kind: 'add' | 'replace'): void
  recoverClipUrl(card: Card): string | null
  twinCards(card: Card): Card[]
  waitForRender(renderId: string, onStatus?: (status: string) => void): Promise<Record<string, unknown>>
  titleStyleForBurn(key: string | undefined): unknown
  clipTitleProfile(card: Card): string | null | undefined
  musicForBurn(card: Card): Promise<unknown>
  footageForBurn(card: Card): unknown
  subtitlesForBurn(card: Card): unknown
  setDownloadBusy(card: Card, busy: boolean, tr?: Tr): void
  applyBurnResult(card: Card, data: Data, title: string, tr: Tr): void
  sessionExpired(): void
  restoreVersionColorGrade(card: Card, data: Data): void
  applyFramingResult(card: Card, data: Data, title: string, tr: Tr): void
}

/** Отдельный от page.late.api слот для портов области actions. */
export interface LateActionPage { actions: LateActionApi | null }

const ready = (late: LateActionPage): LateActionApi => {
  if (!late.actions) throw new Error('Страница редактора ещё собирается: порты действий недоступны')
  return late.actions
}

export const DELETE_DELAY = 5000
export const LOCAL_OP_HOLD = 15000
export const EXT_POLL_MS = 2000

export function createEditorPageActions(
  provider: EditorProvider, late: LateActionPage, cards: EditorPageCards,
  signal?: AbortSignal,
) {
  const api = () => ready(late)
  const snapshot = provider.runSnapshot

  // Порядок как у прежней сборки: результаты, экспорт, сцена, долгие операции,
  // оценки, панель моментов и версии. Порты страницы вызываются позднее.
  const runResults = createRunResults({
    snapshot,
    resetView: platform => api().resetResultsView(platform),
    clearJob: () => api().discardRunCards(),
    peaks: peakChartStore,
    renderClips: (clips, partial) => api().renderClips(clips, partial),
    settleRun: data => api().settleRun(data),
    plot: url => api().renderPlot(url),
    banner: kind => api().showBanner(api().tk(kind === 'partial' ? 'msg_partial' : 'msg_no_subs')),
    noMoments: () => {
      const list = document.getElementById('clipsList')
      if (list) list.innerHTML = '<p class="muted">' + api().tk('msg_no_moments') + '</p>'
    },
  })

  const exportActions = createExportActions({
    clipFileLinks: card => api().clipFileLinks(card),
    clipTitle: card => api().clipTitle(card),
    isValidClipUrl,
    t: (tr, key, fallback) => api().t(tr, key, fallback),
    unbakedDecor: card => api().unbakedDecor(card),
    unbakedCards: () => api().unbakedCards(),
    burnSingleCard: (card, tr) => api().burnSingleCard(card, tr),
    stageCard: key => api().stageCard(key),
    currentJob: () => snapshot.jobId,
  })

  const stageMedia = new StageMedia(() => api().stopMusic())
  const stage = createStageController({
    session: provider.session,
    dialog: () => document.getElementById('clipStage') as HTMLDialogElement | null,
    card: key => api().stageCard(key) as StageCard | null,
    cards: () => document.querySelectorAll<Card>('#clipsList .clip') as unknown as Iterable<StageCard>,
    label: card => api().stageLabel(card as Card),
    deck: { setOpen: key => deckStore.setOpen(key), flash: key => deckStore.flash(key) },
    media: { activate: player => stageMedia.activate(player as HTMLVideoElement | null), close: () => stageMedia.close() },
    subtitles: { apply: card => api().applySubtitlePreview(card as Card), close: () => api().subtitlePreviewClose() },
    tabOpened: (card, tab) => api().tabOpened(card as Card, tab),
    placeToasts: () => placeClipToasts(document.getElementById('clipStage')),
    syncOpsMarks: () => api().syncOpsMarks(),
    closeDownloadMenus: () => document.querySelectorAll('#clipsList .clip__dl-menu')
      .forEach(menu => api().closeDownloadMenu(menu.closest<Card>('.clip'))),
  })

  const clipDeletePorts = () => ({
    job: () => snapshot.jobId,
    delay: DELETE_DELAY,
    setTimer: (fn: () => unknown, ms: number) => setTimeout(fn, ms),
    clearTimer: (timer: unknown) => clearTimeout(timer as ReturnType<typeof setTimeout>),
    deleteClip,
    toast: (text: string, options: { undoKey?: string; error?: boolean }) => api().showClipToast(text, options),
    text: (key: string, fallback: string) => api().t(api().currentTr(), key, fallback),
    refusal: (code: unknown) => api().deleteRefusalText(code),
    rerender: () => api().renderClips(snapshot.clips, snapshot.partial),
    drop: (serverKey: string) => snapshot.dropClip(serverKey),
    signIn: () => api().askToSignIn(),
  })
  const clipExtensionPorts = () => ({
    job: () => snapshot.jobId,
    now: () => Date.now(),
    holdMs: LOCAL_OP_HOLD,
    pollMs: EXT_POLL_MS,
    setInterval: (fn: () => unknown, ms: number) => setInterval(fn, ms),
    clearInterval: (timer: unknown) => clearInterval(timer as ReturnType<typeof setInterval>),
    send: (jobId: string | null, path: string, body: unknown) => sendClipOps(jobId as string, path, body,
      devHeaders as () => Record<string, string>),
    fetch: (jobId: string) => fetchJob(jobId, api().logAt()),
    apply: (data: unknown) => api().applyRunUpdate(data),
    rerender: () => api().renderClips(snapshot.clips, snapshot.partial),
    signIn: () => api().askToSignIn(),
    refused: (status: number, detail: unknown) => { api().showClipToast(api().clipOpsRefusal(status, detail), { error: true }) },
  })
  const titleBurnPorts = () => ({
    job: () => snapshot.jobId,
    card: (key: string) => api().stageCard(key),
    twins: (card: Card) => api().twinCards(card),
    title: (card: Card) => api().clipTitle(card),
    links: (card: Card) => api().clipFileLinks(card),
    recover: (card: Card) => api().recoverClipUrl(card),
    validUrl: isValidClipUrl,
    payload: createTitleBurnPayload({
      validUrl: isValidClipUrl,
      profile: card => api().clipTitleProfile(card),
      style: key => api().titleStyleForBurn(key),
      grade: key => pickColorGrade(colorGradeStore.get(key as string)),
      music: card => api().musicForBurn(card),
      footage: card => api().footageForBurn(card),
      subtitles: card => api().subtitlesForBurn(card),
    }),
    submit: (payload: object, { onAccepted, onStatus }: { onAccepted(): void; onStatus(state: string): void }) =>
      submitRenderRequest<Record<string, unknown>>('title', '/api/clips/rerender-title', payload,
        { onAccepted, waitForRender: id => api().waitForRender(id, onStatus) }),
    busy: (card: Card, busy: boolean, tr: Tr) => api().setDownloadBusy(card, busy, tr),
    apply: (card: Card, data: Data, title: string, tr: Tr) => api().applyBurnResult(card, data, title, tr),
    sessionExpired: () => api().sessionExpired(),
    t: (tr: Tr, key: string, fallback: string) => api().t(tr, key, fallback),
  })
  const framingPorts = () => createFramePagePorts({
    alive: () => !signal?.aborted,
    job: () => snapshot.jobId,
    store: framingStore,
    grades: colorGradeStore,
    links: card => api().clipFileLinks(card),
    recover: card => api().recoverClipUrl(card),
    validUrl: isValidClipUrl,
    waitForRender: (id, onStatus) => api().waitForRender(id, onStatus),
    cardForKey: key => api().stageCard(key),
    twins: card => api().twinCards(card),
    title: card => api().clipTitle(card),
    applyBurn: (card, data, title, tr) => api().applyBurnResult(card, data, title, tr),
    sessionExpired: () => api().sessionExpired(),
    t: (tr, key, fallback) => api().t(tr, key, fallback),
  })
  const editorOperations = provider.operations.provide(() => createEditorOperations({
    deletes: clipDeletePorts(), extension: clipExtensionPorts(),
    titleBurn: titleBurnPorts(), framing: framingPorts(),
  }))
  const clipRatings = createPageClipRatings({ runId: () => runResults.runId || '', save: saveRating, root: document })

  let momentsPanel: ReturnType<typeof createMomentsPanel>
  const momentsActions = {
    close: () => {
      momentsPanel.close()
      document.getElementById('clipPickBtn')?.focus()
    },
    pick: (button: { closest(selector: string): unknown }, kind: 'add' | 'replace') => {
      api().pickMoment(button, kind)
    },
  }
  momentsPanel = createMomentsPanel({
    box: () => document.getElementById('clipMoments') as unknown as MomentsBox | null,
    button: () => document.getElementById('clipPickBtn'),
    job: () => snapshot.jobId,
    fetch: jobId => fetchMoments(jobId as string),
    draw: (box, view) => renderMomentsPanel(box, view, momentsActions),
    clear: box => clearMomentsPanel(box),
    texts: () => { const tr = api().currentTr(); return (key, fallback) => api().t(tr, key, fallback) },
    showList: list => api().renderMomentList(list),
    listView: list => api().momentListView(list),
    signIn: () => api().askToSignIn(),
    replace: (target, candidate) => api().requestClipReplace(target, candidate),
    add: candidate => api().requestClipOps(CLIP_ADD_PATH, { candidate_id: candidate }),
    added: () => { api().showClipToast(api().t(api().currentTr(), 'js_ops_added', 'Режу — новые клипы появятся в конце колоды')) },
  })

  const versionActions = createVersionPageActions({
    alive: () => !signal?.aborted,
    job: () => snapshot.jobId,
    versions: versionStore,
    restores: restoreStore,
    links: card => api().clipFileLinks(card),
    recover: card => api().recoverClipUrl(card),
    validUrl: isValidClipUrl,
    switchVersion: switchClipVersion,
    restoreTitle: restoreClipTitle,
    fetchJob: jobId => fetchJob(jobId, null, { timeoutMs: 8000 }),
    serverKey: clipServerKey,
    twins: card => api().twinCards(card),
    title: card => api().clipTitle(card),
    restoreStyle: (target, style) => cards.titleStyle.restore(target, style),
    restoreColor: (target, data) => api().restoreVersionColorGrade(target, data),
    applyFrame: (target, data, title, tr) => api().applyFramingResult(target, data, title, tr),
    applyRestored: (target, data, title, tr) => api().applyBurnResult(target, data, title, tr),
    sessionExpired: () => api().sessionExpired(),
    t: (tr, key, fallback) => api().t(tr, key, fallback),
  })

  return { runResults, exportActions, stageMedia, stage, editorOperations, clipRatings, momentsPanel, versionActions }
}

export type EditorPageActions = ReturnType<typeof createEditorPageActions>
