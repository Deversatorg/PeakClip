/* Страничные решения для дорезки и замены. Очередь и опрос держит
   clipExtension; здесь — подписи, карточка окна и действия после ответа. */

import type { ClipOpsAccepted } from '../../shared/api/clipOps'
import type { RefusalDetail } from '../../shared/api/clipRefusals'
import { clipOpsRefusal as clipOpsRefusalOf } from '../../shared/api/clipRefusals'
import { clipDomKey, type ClipKeys, type RunFacts } from './clipRules'
import type { ClipExtension, Extension, OpsNews } from './clipExtension'
import {
  announceClipOps, pendingClipTiles, requestPageClipAdd,
  requestPageClipReplace, syncClipOpsMarks,
} from './clipOpsPage'

type Say = (key: string, fallback: string) => string

export function announceOpsPage(news: OpsNews, ports: {
  say: Say
  language(): string | null
  toast(text: string, options?: { error: boolean }): void
}): void {
  announceClipOps(news, ports)
}

export function pendingTilesPage(clips: readonly ClipKeys[], run: RunFacts, ports: {
  openOps: ClipExtension['openOps']
  isNativeVertical(clip: ClipKeys): boolean
  say: Say
}) {
  return pendingClipTiles(clips, run, {
    openOps: ports.openOps,
    isNativeVertical: ports.isNativeVertical,
  }, ports.say)
}

export function syncOpsMarksPage(ports: {
  allowed(): boolean
  replacingTargets(): Set<string>
  say: Say
  setReplacing(keys: Set<string>, label: string): void
  currentServerKey(): string | null
  disableStageActions(busy: boolean): void
}): void {
  syncClipOpsMarks(ports)
}

export function clipOpsRefusalPage(status: number, detail: RefusalDetail | string | null | undefined, ports: {
  say: Say
  quota(detail: RefusalDetail): string
  serverText(code: string): string
}): string {
  return clipOpsRefusalOf(status, detail, ports)
}

export async function requestClipOpsPage(path: string, body: unknown, ports: {
  allowed(): boolean
  send(path: string, body: unknown): Promise<ClipOpsAccepted | null>
}): Promise<ClipOpsAccepted | null> {
  if (!ports.allowed()) return null
  return ports.send(path, body)
}

export function requestClipAddPage(button: { disabled: boolean } | null, ports: {
  count(): string
  send(path: string, body: { count: number }): Promise<ClipOpsAccepted | null>
  added(): void
}): Promise<void> {
  return requestPageClipAdd(button, ports)
}

export function requestClipReplacePage(serverKey: string, candidateId: string | null, ports: {
  allowed(): boolean
  replacingTargets(): Set<string>
  hidden(serverKey: string): boolean
  replaceOnce<T>(serverKey: string, run: () => Promise<T>): Promise<T | null>
  send(path: string, body: { candidate_id?: string }): Promise<ClipOpsAccepted | null>
  replacing(): void
}): Promise<ClipOpsAccepted | null> {
  return requestPageClipReplace(serverKey, candidateId, ports)
}

interface RunUpdate {
  clips?: ClipKeys[]
  extension?: Extension | null
}

export function applyRunUpdatePage(data: RunUpdate, ports: {
  extension: ClipExtension
  currentCard(): { dataset: { serverKey?: string } } | null
  renderClips(clips: ClipKeys[], partial: boolean, follow: string | null): void
  openStage(key: string): void
  announce(news: OpsNews): void
  momentsOpen(): boolean
  loadMoments(): void
  stopWatch(): void
}): void {
  const clips = data.clips || []
  const { news, changed } = ports.extension.update(clips, data.extension)
  if (changed) {
    // Окно на заменённом клипе переходит на замену, а не закрывается.
    const open = ports.currentCard()
    let follow: string | null = null
    if (open) {
      const op = news.done.find(o => o.op === 'replace' && o.target === open.dataset.serverKey)
      const at = op ? clips.findIndex(c => c.uid === op.result_uid) : -1
      if (at >= 0) follow = clipDomKey(clips[at]!, at)
    }
    ports.renderClips(clips, false, follow)
    if (follow) ports.openStage(follow)
    ports.announce(news)
    if (ports.momentsOpen() && (news.done.length || news.failed.length)) ports.loadMoments()
  }
  if (!ports.extension.busy()) ports.stopWatch()
}
