import type { OpsNews } from './clipExtension'
import { CLIP_ADD_PATH, clipReplaceBody, clipReplacePath, type ClipOpsAccepted } from '../../shared/api/clipOps'
import { pendingTiles as pendingTilesOf, type ClipKeys, type PendingTileReaders, type RunFacts } from './clipRules'

/** Сообщения о дорезке: страница передаёт язык и место для сообщения.
 * В одном ответе отказ показываем раньше успеха. */
export function announceClipOps(news: OpsNews, ports: {
  say(key: string, fallback: string): string
  language(): string | null
  toast(text: string, options?: { error: boolean }): void
}): void {
  if (news.failed.length) {
    const first = news.failed[0]!
    // Сервер объясняет отказ по-русски; в остальных языках оставляем общую
    // переведённую фразу, чтобы не смешивать языки в одном сообщении.
    const reason = first.error && (ports.language() || 'ru') === 'ru'
      ? ' ' + first.error : ''
    const text = news.failed.length > 1
      ? ports.say('js_ops_failed_n', 'Не получилось клипов: {n}.').replace('{n}', String(news.failed.length))
      : first.op === 'replace'
        ? ports.say('js_ops_failed_replace', 'Клип не заменён.')
        : ports.say('js_ops_failed_add', 'Новый клип не получился.')
    ports.toast(text + reason, { error: true })
  }
  if (news.done.length) {
    const first = news.done[0]!
    ports.toast(news.done.length > 1
      ? ports.say('js_ops_done_n', 'Готово клипов: {n}').replace('{n}', String(news.done.length))
      : first.op === 'replace'
        ? ports.say('js_ops_done_replace', 'Клип заменён')
        : ports.say('js_ops_done_add', 'Новый клип готов'))
  }
}

/** Запрашиваем подпись лениво: запрещённому прогону заготовки не нужны. */
export function pendingClipTiles(
  clips: readonly ClipKeys[], run: RunFacts,
  readers: Pick<PendingTileReaders, 'openOps' | 'isNativeVertical'>,
  say: (key: string, fallback: string) => string,
) {
  return pendingTilesOf(clips, run, {
    ...readers,
    label: working => working ? say('js_clip_cutting', 'Режу клип…')
      : say('js_clip_queued', 'Ждёт очереди…'),
  })
}

/** Пометка замены в колоде и на двух кнопках открытой карточки. */
export function syncClipOpsMarks(ports: {
  allowed(): boolean
  replacingTargets(): Set<string>
  say(key: string, fallback: string): string
  setReplacing(keys: Set<string>, label: string): void
  currentServerKey(): string | null
  disableStageActions(busy: boolean): void
}): void {
  const busy = ports.allowed() ? ports.replacingTargets() : new Set<string>()
  ports.setReplacing(busy, ports.say('js_clip_replacing', 'Заменяю…'))
  const serverKey = ports.currentServerKey()
  ports.disableStageActions(serverKey !== null && busy.has(serverKey))
}

/** Счётчик и кнопка принадлежат странице; здесь — решение и запрос. */
export async function requestPageClipAdd(button: { disabled: boolean } | null, ports: {
  count(): string
  send(path: string, body: { count: number }): Promise<ClipOpsAccepted | null>
  added(): void
}): Promise<void> {
  const count = Math.max(1, Math.min(20, parseInt(ports.count(), 10) || 1))
  if (button) button.disabled = true
  try {
    const data = await ports.send(CLIP_ADD_PATH, { count })
    if (data) ports.added()
  } finally {
    if (button) button.disabled = false
  }
}

/** Один запрос замены на клип, пока ждём первый ответ. */
export async function requestPageClipReplace(serverKey: string, candidateId: string | null, ports: {
  allowed(): boolean
  replacingTargets(): Set<string>
  hidden(serverKey: string): boolean
  replaceOnce<T>(serverKey: string, run: () => Promise<T>): Promise<T | null>
  send(path: string, body: { candidate_id?: string }): Promise<ClipOpsAccepted | null>
  replacing(): void
}): Promise<ClipOpsAccepted | null> {
  if (!serverKey || !ports.allowed()) return null
  if (ports.replacingTargets().has(serverKey) || ports.hidden(serverKey)) return null
  const data = await ports.replaceOnce(serverKey,
    () => ports.send(clipReplacePath(serverKey), clipReplaceBody(candidateId)))
  if (data) ports.replacing()
  return data
}
