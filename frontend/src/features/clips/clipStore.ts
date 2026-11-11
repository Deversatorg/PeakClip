/* Хранилище клипов страницы: что сервер прислал про каждый клип прогона.

   Страница кладёт сюда ссылки клипа при отрисовке, а карточка, у которой
   собственная ссылка пропала, находит их здесь (recoverClipUrl). Искать можно
   только по прогону и клипу: имя файла у
   разных прогонов совпадает, и ссылка по одному имени вернула бы чужую
   версию из другого прогона. Поэтому ключ записи начинается с прогона, а по
   одному имени файла запись не ищет никто.

   Функции поиска и записи чистые — без DOM и глобалов. Хранилище, номер
   прогона страницы и mediaUrl приходят аргументами. Общая карта ниже сохраняет
   прежний срок жизни карты из legacy.js. В legacy.js storeClipData и
   recoverClipUrl остаются обёртками с прежними именами: первая берёт у
   страницы номер прогона, вторая разбирает карточку (первые два шага и
   ссылки в её разметке; это до этапа 5), а хранилище спрашивает здесь. */

import { isValidClipUrl } from '../../shared/api/clipUrls'
import { clipDomKey, type ClipKeys } from './clipRules'

/** Клип из ответа сервера в той части, которую читает хранилище. */
export interface ClipSource extends ClipKeys {
  /** Прогон клипа; у клипа из истории он свой, у свежего — прогон страницы. */
  run_id?: string
  subtitle_url?: string
}

/** Что хранится про клип. Ссылки уже закодированы (mediaUrl) или пусты. */
export interface StoredClip {
  url: string
  vertical_url: string
  subtitle_url: string
  candidate_id: string
  clip: string
  run_id: string
}

/* Та же общая карта, которая до порции 6.3 жила в legacy.js. Сохранение её
   срока жизни важно: повторный вход в редактор не обнулял ссылки страницы. */
export const clipStore = new Map<string, StoredClip>()

/** Хранилище страницы — Map; модулю нужны только эти три метода. */
export interface ClipStore {
  has(key: string): boolean
  get(key: string): StoredClip | undefined
  set(key: string, value: StoredClip): unknown
}

/**
 * Ключ записи по кандидату (один на момент во всём прогоне): внутри прогона, а
 * пока у клипа прогона нет, — общий.
 */
export function candidateKey(runId: string, candidateId: string): string {
  return runId ? `run:${runId}:cand:${candidateId}` : 'cand:' + candidateId
}

/** Ключ записи по ключу клипа (clipDomKey или clipKey карточки), так же по прогону. */
export function cardKey(runId: string, key: string): string {
  return runId ? `run:${runId}:key:${key}` : 'key:' + key
}

/** Ключ записи по имени файла: только внутри прогона, без прогона такой записи нет. */
export function fileKey(runId: string, clipName: string): string {
  return `run:${runId}:clip:${clipName}`
}

/**
 * Положить клип в хранилище. Прогон берётся в таком порядке: свой у клипа,
 * переданный, прогон страницы (currentRun); не нашёлся ни один — запись
 * общая. Под каждым из ключей (кандидат, ключ клипа, а в прогоне ещё и имя
 * файла) лежит одна и та же запись.
 */
export function storeClipData(
  store: Pick<ClipStore, 'set'>,
  c: ClipSource | null | undefined,
  i: number,
  runId: string | null | undefined,
  currentRun: string | null | undefined,
  mediaUrl: (url: string) => string,
): void {
  if (!c) return
  const effectiveRunId = c.run_id || runId || currentRun || ''
  const wide = c.url ? mediaUrl(c.url) : ''
  const vert = c.vertical_url ? mediaUrl(c.vertical_url) : ''
  const candId = c.candidate_id || ''
  const domKey = clipDomKey(c, i)
  const clipName = c.clip || ''

  const data: StoredClip = {
    url: wide,
    vertical_url: vert,
    subtitle_url: c.subtitle_url ? mediaUrl(c.subtitle_url) : '',
    candidate_id: candId,
    clip: clipName,
    run_id: effectiveRunId,
  }

  if (candId) store.set(candidateKey(effectiveRunId, candId), data)
  if (domKey) store.set(cardKey(effectiveRunId, domKey), data)
  if (effectiveRunId && clipName) store.set(fileKey(effectiveRunId, clipName), data)
}

/** Годная ссылка из записи под ключом; записи нет или ссылка негодна — null. */
function validUrlAt(store: ClipStore, key: string): string | null {
  if (!store.has(key)) return null
  const item = store.get(key) as StoredClip
  return isValidClipUrl(item.url) ? item.url : null
}

/**
 * Ссылка на клип из хранилища для карточки, у которой своя пропала: сначала
 * запись по кандидату, потом по ключу клипа; запись с негодной ссылкой
 * пропускается. Ищет строго в своём прогоне (runId), без прогона — только среди
 * общих записей. Ничего годного — null: чужую ссылку не берёт.
 */
export function storedClipUrl(
  store: ClipStore,
  runId: string,
  candidateId: string | null,
  clipKey: string | null,
): string | null {
  if (candidateId) {
    const found = validUrlAt(store, candidateKey(runId, candidateId))
    if (found !== null) return found
  }
  if (clipKey) {
    const found = validUrlAt(store, cardKey(runId, clipKey))
    if (found !== null) return found
  }
  return null
}
