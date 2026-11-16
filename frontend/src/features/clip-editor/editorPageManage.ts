import { errorText } from '../../components/auth/messages.js'
import { quotaRefusal } from '../../quotaForm.js'
import { clock } from '../../shared/format/clock'
import { deckStore } from '../clips/deckStore'
import { clipHiddenPage, extendAllowedPage, manageAllowedPage, replaceAllowedPage, runRulesPage, settleRunPage, syncManagePage } from '../clips/clipManagePage'
import { deleteRefusalTextPage, requestClipDeletePage, setDeleteOwnerPage, undoClipDeletePage } from '../clips/clipDeletePage'
import { announceOpsPage, applyRunUpdatePage, clipOpsRefusalPage, pendingTilesPage, requestClipAddPage, requestClipOpsPage, requestClipReplacePage, syncOpsMarksPage } from '../clips/clipExtensionPage'
import { momentListViewPage, replaceChoicesPage } from '../clips/momentsPage'
import { showClipToastPage } from '../clips/clipToastPage.jsx'
import { isNativeVertical } from './clipCardModel'
import { DELETE_DELAY } from './editorPageActions'
import type { EditorPageContext } from './editorPageContext'

type Tr = Record<string, string>
type Clip = Parameters<typeof clipHiddenPage>[0]
type RunUpdate = Parameters<typeof applyRunUpdatePage>[0]

/** Правила набора, удаление, дорезка и моменты одной страницы редактора.
 * Отложенные операции принадлежат провайдеру и переживают закрытие окна. */
export function createEditorPageManage(page: EditorPageContext, ports: {
  element(id: string): HTMLElement | null
  currentTr(): Tr
  t(tr: Tr, key: string, fallback: string): string
  tk(key: string, fallback: string): string
  stageCard(key: string | null): HTMLElement | null
  renderClips(clips: unknown[], partial?: boolean, follow?: string | null): void
  openStage(key: string): void
}) {
  const snapshot = page.run.snapshot
  const flags = page.run.flags
  const { clipDeletes, clipExtension } = page.actions.editorOperations
  const { stage, momentsPanel } = page.actions
  const element = ports.element
  let serviceMode = false
  let disposed = false
  const toastHandles = new Set<{ remove(): void }>()

  function runRules() {
    return runRulesPage({
      serviceMode,
      settled: flags.settled,
      comparison: flags.comparison,
      job: snapshot.jobId,
      union: flags.union,
      single: flags.single,
      sequential: flags.sequential,
    }, () => element('clipDeck'))
  }
  function clipHidden(clip: Clip) { return clipHiddenPage(clip, snapshot.jobId, clipDeletes.pending, clipDeletes.gone) }
  function manageAllowed() { return manageAllowedPage(runRules()) }
  function extendAllowed() { return extendAllowedPage(runRules()) }
  function replaceAllowed() { return replaceAllowedPage(runRules()) }
  function openOps() { return clipExtension.openOps() }
  function extensionBusy() { return clipExtension.busy() }
  function replacingTargets() { return clipExtension.replacingTargets() as Set<string> }
  function adoptExtension(ext: Parameters<typeof clipExtension.adopt>[0], announce: boolean) {
    return clipExtension.adopt(ext, announce)
  }
  function watchExtension() { clipExtension.watch() }
  function stopExtensionWatch() { clipExtension.stop() }

  function syncManage() {
    syncManagePage({
      manageAllowed, replaceAllowed, extendAllowed,
      sequential: () => flags.sequential,
      setManage: (on, replace) => deckStore.setManage(on, replace),
      setStageVisibility: (remove, replace) => page.provider.stageManage.setVisibility(remove, replace),
      element: element as Parameters<typeof syncManagePage>[0]['element'], translate: ports.tk,
      closeMoments: () => momentsPanel.close(), syncOpsMarks,
    })
  }
  function settleRun(data: unknown) {
    settleRunPage(data, {
      settle: value => flags.settle(value as Parameters<typeof flags.settle>[0]), adopt: adoptExtension,
      syncManage, manageAllowed, extensionBusy, watchExtension,
    })
  }

  function showClipToast(text: string, { undoKey = '', error = false }: { undoKey?: string; error?: boolean } = {}) {
    if (disposed) return { remove() {} }
    const original = showClipToastPage(text, { undoKey, error }, {
      dialog: () => element('clipStage'),
      undoLabel: () => ports.t(ports.currentTr(), 'js_undo', 'Отменить'),
      undoMs: DELETE_DELAY,
      undo: (pkey: string) => undoClipDelete(pkey),
    })
    const handle = { remove() { original.remove(); toastHandles.delete(handle) } }
    toastHandles.add(handle)
    return handle
  }
  function disposeToasts(): void {
    disposed = true
    for (const handle of toastHandles) handle.remove()
  }
  function deleteRefusalText(code: unknown) {
    const tr = ports.currentTr()
    return deleteRefusalTextPage(code as string, (key, text) => ports.t(tr, key, text))
  }
  function requestClipDelete(serverKey: string, fromTile: boolean) {
    requestClipDeletePage(serverKey, fromTile, {
      allowed: manageAllowed,
      busy: key => clipDeletes.busy(key),
      leave: key => stage.leave(key),
      neighbour: key => deckStore.neighbour(key),
      start: key => clipDeletes.start(key),
      focus: key => deckStore.focus(key),
    })
  }
  function setDeleteOwner(owner: string) {
    setDeleteOwnerPage(owner, {
      setOwner: value => clipDeletes.setOwner(value),
      job: () => snapshot.jobId,
      rerender: () => ports.renderClips(snapshot.clips, snapshot.partial),
    })
  }
  function undoClipDelete(pkey: string) {
    undoClipDeletePage(pkey, {
      undo: key => clipDeletes.undo(key),
      focus: key => deckStore.focus(key),
    })
  }

  function announceOps(news: Parameters<typeof announceOpsPage>[0]) {
    const tr = ports.currentTr()
    announceOpsPage(news, {
      say: (key, fallback) => ports.t(tr, key, fallback),
      language: () => localStorage.getItem('ui_lang'),
      toast: (text, options) => { showClipToast(text, options) },
    })
  }
  function pendingTiles(tr: Tr, clips: Parameters<typeof pendingTilesPage>[0]) {
    return pendingTilesPage(clips, runRules(), {
      openOps, isNativeVertical,
      say: (key, fallback) => ports.t(tr, key, fallback),
    })
  }
  function syncOpsMarks() {
    const tr = ports.currentTr()
    syncOpsMarksPage({
      allowed: manageAllowed, replacingTargets,
      say: (key, fallback) => ports.t(tr, key, fallback),
      setReplacing: (keys, label) => deckStore.setReplacing(keys, label),
      currentServerKey: () => ports.stageCard(page.view.session.getSnapshot().selectedKey)?.dataset.serverKey ?? null,
      disableStageActions: busy => page.provider.stageManage.setBusy(busy),
    })
  }
  function clipOpsRefusal(status: number, detail: Parameters<typeof clipOpsRefusalPage>[1]) {
    const tr = ports.currentTr()
    return clipOpsRefusalPage(status, detail, {
      say: (key, text) => ports.t(tr, key, text),
      quota: quotaRefusal,
      serverText: code => errorText(ports.tk, code),
    })
  }
  async function requestClipOps(path: string, body: unknown) {
    return requestClipOpsPage(path, body, {
      allowed: extendAllowed,
      send: (nextPath, nextBody) => clipExtension.send(nextPath, nextBody),
    })
  }
  async function requestClipAdd(button: { disabled: boolean } | null) {
    return requestClipAddPage(button, {
      count: () => { const field = element('clipAddCount') as HTMLInputElement | null; return field ? field.value : '1' },
      send: (path, body) => requestClipOps(path, body),
      added: () => {
        const tr = ports.currentTr()
        showClipToast(ports.t(tr, 'js_ops_added', 'Режу — новые клипы появятся в конце колоды'))
      },
    })
  }
  async function requestClipReplace(serverKey: string, candidateId: string | null = null) {
    return requestClipReplacePage(serverKey, candidateId, {
      allowed: replaceAllowed, replacingTargets,
      hidden: key => clipHidden({ uid: key }),
      replaceOnce: (key, run) => clipExtension.replaceOnce(key, run),
      send: (path, body) => requestClipOps(path, body),
      replacing: () => {
        const tr = ports.currentTr()
        showClipToast(ports.t(tr, 'js_ops_replacing', 'Режу замену — старый клип останется, пока новый не готов'))
      },
    })
  }
  function applyRunUpdate(data: RunUpdate) {
    applyRunUpdatePage(data, {
      extension: clipExtension,
      currentCard: () => stage.current(),
      renderClips: (clips, partial, follow) => ports.renderClips(clips, partial, follow),
      openStage: ports.openStage,
      announce: announceOps,
      momentsOpen: () => !!momentsPanel.list,
      loadMoments: () => { void momentsPanel.load() },
      stopWatch: stopExtensionWatch,
    })
  }

  function closeMoments() { momentsPanel.close() }
  function toggleMoments() { momentsPanel.toggle() }
  function renderMomentList(list: unknown[]) { momentsPanel.show(list as Parameters<typeof momentsPanel.show>[0]) }
  function pickMoment(button: { closest(selector: string): unknown }, kind: 'add' | 'replace') {
    return momentsPanel.pick(button as Parameters<typeof momentsPanel.pick>[0], kind)
  }
  function replaceChoices() {
    return replaceChoicesPage(snapshot.clips, { hidden: clipHidden, replacingTargets })
  }
  function momentListView(list: unknown[]) {
    const tr = ports.currentTr()
    return momentListViewPage(list as Parameters<typeof momentListViewPage>[0], {
      say: (key, fallback) => ports.t(tr, key, fallback),
      clock, replaceAllowed, replaceChoices,
    })
  }

  return {
    setServiceMode(enabled: boolean) { serviceMode = enabled },
    runRules, clipHidden, manageAllowed, extendAllowed, replaceAllowed, syncManage, settleRun,
    showClipToast, disposeToasts, deleteRefusalText, requestClipDelete, setDeleteOwner, undoClipDelete,
    openOps, extensionBusy, replacingTargets, adoptExtension, announceOps, pendingTiles,
    syncOpsMarks, clipOpsRefusal, requestClipOps, requestClipAdd, requestClipReplace,
    watchExtension, stopExtensionWatch, applyRunUpdate,
    closeMoments, toggleMoments, renderMomentList, pickMoment, replaceChoices, momentListView,
  }
}
