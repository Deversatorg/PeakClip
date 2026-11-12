import { clipDomKey } from '../clips/clipRules'
import { runStore } from '../run/runStore'
import { fetchJob } from '../../shared/api/jobs'
import { createHistoryOpen } from './historyOpen'
import type { EditorPageContext } from './editorPageContext'

type Clips = ReturnType<EditorPageContext['actions']['runResults']['openFinished']>

/** Открытие завершённого прогона из истории принадлежит странице редактора. */
export function createEditorPageHistory(page: EditorPageContext, ports: {
  titleMetaReady(): Promise<unknown>
  signIn(): void
  banner(key: 'err_edit_open' | 'err_edit_empty', fallback: string): void
  renderClips(clips: Clips): void
  openStage(key: string | undefined): void
  stageCard(key: string | undefined): HTMLElement | null
  openDecorTab(card: HTMLElement, tab: string): void
  firstUnbakedTab(card: HTMLElement): string
  currentTr(): Record<string, string>
}) {
  const { runResults, exportActions } = page.actions
  return createHistoryOpen({
    fetchJob,
    epoch: () => runStore.getSnapshot().epoch,
    titleMetaReady: ports.titleMetaReady,
    signIn: ports.signIn,
    unavailable: () => ports.banner('err_edit_open',
      'Не удалось открыть клип для правки. Вернитесь в историю и попробуйте ещё раз.'),
    empty: () => ports.banner('err_edit_empty',
      'В этом прогоне не осталось клипов: похоже, срок хранения вышел.'),
    apply: (jobId, candidateId, intent, data) => {
      // История показывает только законченные прогоны. При смене прогона
      // карточки прошлого снимаются, а правила набора берутся из ответа.
      const clips = runResults.openFinished(jobId,
        data as unknown as Parameters<typeof runResults.openFinished>[1])
      ports.renderClips(clips)
      // У пары двух топов первая карточка момента открывается по общему хэшу.
      const hash = clipDomKey({ candidate_id: candidateId ?? undefined }, 0)
      const keys = page.view.session.getSnapshot().clipKeys
      const key = (candidateId && keys.find(k => k === hash || k.endsWith('-' + hash))) || keys[0]
      ports.openStage(key)
      const card = ports.stageCard(key)
      if (card && intent === 'edit') ports.openDecorTab(card, ports.firstUnbakedTab(card))
      else if (card && intent === 'burn') void exportActions.burnAndDownload(card, ports.currentTr())
    },
  })
}
