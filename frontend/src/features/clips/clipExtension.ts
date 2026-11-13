/* Дорезка и замена клипов (этап 5, порция 5.5г; вынесено из legacy.js без
   изменения поведения).

   Правду о том, что режется, держит сервер — поле extension прогона: операции
   с состоянием pending/working/done/failed. Нажатие отправляет операцию, сервер
   отвечает 202 и режет в очереди видеокарты; дальше страница опрашивает
   прогон, пока у его дорезки есть несделанные операции. Здесь — дорезка, какой
   её видит страница, последние виденные состояния операций (о том, что
   закончилось, говорится сообщением), опрос и замены, ответа на которые ещё
   нет. Что рисовать и что сказать человеку — в editorPageManage. */

import type { ClipOpsAccepted, ClipOpsDetail, ClipOpsReply } from '../../shared/api/clipOps'
import type { StateReply } from '../../shared/api/jobs'
import { clipServerKey, extensionActive, extensionBusy } from './clipRules'
import { clipSignature } from './deckModel'

/** Операция дорезки, как её присылает сервер; local — когда принята этой вкладкой (202). */
export interface ExtensionOp {
  id: string
  op: string
  state: string
  target?: string | null
  result_uid?: string | null
  error?: string
  local?: number
}

export interface Extension {
  id?: string
  status?: string
  ops: ExtensionOp[]
  [field: string]: unknown
}

/** Что закончилось с прошлого ответа. */
export interface OpsNews { done: ExtensionOp[]; failed: ExtensionOp[] }

export interface ClipExtensionDeps {
  /** Прогон на экране сейчас. */
  job(): string | null
  now(): number
  /** Сколько держать принятую операцию, которой ещё нет в опросе. */
  holdMs: number
  pollMs: number
  setInterval(fn: () => unknown, ms: number): unknown
  clearInterval(timer: unknown): void
  send(jobId: string | null, path: string, body: unknown): Promise<ClipOpsReply>
  fetch(jobId: string): Promise<StateReply>
  /** Ответ опроса прогона на экране: набор и дорезка (applyRunUpdate). */
  apply(data: unknown): void
  /** Перерисовать колоду по последнему ответу. */
  rerender(): void
  signIn(): void
  refused(status: number, detail: ClipOpsDetail): void
}

/** Несделанные операции дорезки: ждут очереди или режутся. */
export function openOpsOf(ext: { ops?: ExtensionOp[] } | null | undefined): ExtensionOp[] {
  return ((ext && ext.ops) || []).filter(op => op.state === 'pending' || op.state === 'working')
}

export function createClipExtension(deps: ClipExtensionDeps) {
  let current: Extension | null = null      // активная или последняя дорезка
  const states = new Map<string, string>()  // id операции → последнее виденное состояние
  let seen = ''                             // подпись последнего применённого ответа опроса
  let poller: unknown = null
  let polling = false
  let disposed = false
  // Замены, ответа на которые ещё нет: о них узнаёт только ответ, и второй
  // быстрый клик ушёл бы вторым запросом (сервер ответил бы 409 «уже заменяется»).
  const sending = new Set<string>()

  const openOps = () => openOpsOf(current)

  const api = {
    get current() { return current },
    openOps,
    busy: () => extensionBusy(current, openOps),
    replacingTargets: () => new Set(openOps().filter(op => op.op === 'replace').map(op => op.target)),

    /* Принять дорезку из ответа сервера. Возвращает операции, которые с
       прошлого раза закончились. announce=false — первое знакомство с прогоном:
       исходы, случившиеся без этой вкладки, не новость. */
    adopt(ext: Extension | null | undefined, announce: boolean): OpsNews {
      const now = deps.now()
      const server = (ext && ext.ops) || []
      const ids = new Set(server.map(op => op.id))
      // Операция принята (202), а опрос, ушедший до приёма, её ещё не знает:
      // без удержания заготовка мигнула бы и пропала до следующего опроса.
      const held = ((current && current.ops) || [])
        .filter(op => op.local && !ids.has(op.id) && now - op.local < deps.holdMs)
      const done: ExtensionOp[] = []
      const failed: ExtensionOp[] = []
      for (const op of server) {
        const prev = states.get(op.id)
        if (announce && prev && prev !== op.state) {
          if (op.state === 'done') done.push(op)
          else if (op.state === 'failed') failed.push(op)
        }
        states.set(op.id, op.state)
      }
      current = ext || held.length
        ? Object.assign({ status: 'queued' }, ext || {}, { ops: server.concat(held) })
        : null
      return { done, failed }
    },

    /* Ответ опроса: дорезка принята, changed — набор или операции не такие,
       как в прошлый раз, или что-то закончилось: странице есть что рисовать. */
    update(clips: unknown[], ext: Extension | null | undefined): { news: OpsNews; changed: boolean } {
      const news = api.adopt(ext, true)
      const sig = JSON.stringify([
        clips.map(c => clipServerKey(c as never) + '|' + clipSignature(c as never)),
        (current && current.ops || []).map(op => op.id + ':' + op.state),
      ])
      if (sig === seen && !news.done.length && !news.failed.length) return { news, changed: false }
      seen = sig
      return { news, changed: true }
    },

    /* Отправить операцию. Возвращает ответ 202 или null — отказ уже объяснён. */
    async send(path: string, body: unknown): Promise<ClipOpsAccepted | null> {
      if (disposed) return null
      const jobId = deps.job()
      const reply = await deps.send(jobId, path, body)
      if (disposed) return null
      if (reply.kind === 'signin') { deps.signIn(); return null }
      if (reply.kind === 'refused') {
        deps.refused(reply.status, reply.detail)
        return null
      }
      const data = reply.data
      if (jobId !== deps.job()) return data

      const now = deps.now()
      const currentOps = (current && current.ops) || []
      const known = new Set(currentOps.map(op => op?.id))
      const fresh = (data.ops || []).filter(op => !known.has(op?.id))
        .map((op): ExtensionOp => Object.assign({}, op, { local: now }))
      fresh.forEach(op => states.set(op.id, op.state))
      current = {
        id: data.extension_id,
        status: extensionActive(current) ? current!.status : 'queued',
        ops: currentOps.concat(fresh),
      }
      seen = ''
      deps.rerender()
      api.watch()
      return data
    },

    /* Замена: пока ответа нет, второй запрос на тот же клип не уходит. */
    async replaceOnce<T>(serverKey: string, run: () => Promise<T>): Promise<T | null> {
      const key = deps.job() + ':' + serverKey
      if (sending.has(key)) return null
      sending.add(key)
      try {
        return await run()
      } finally {
        sending.delete(key)
      }
    },

    watch() {
      if (disposed) return
      const jobId = deps.job()
      if (poller || !jobId) return
      poller = deps.setInterval(() => api.poll(jobId), deps.pollMs)
    },

    stop() {
      if (poller) deps.clearInterval(poller)
      poller = null
    },

    dispose() {
      disposed = true
      api.stop()
    },

    async poll(jobId: string) {
      if (disposed) return
      if (jobId !== deps.job()) { api.stop(); return }
      // Медленный ответ не обгоняется следующим: старый набор поверх нового
      // вернул бы заменённый клип на секунду.
      if (polling) return
      polling = true
      try {
        const reply = await deps.fetch(jobId)
        if (disposed) return
        if (reply.kind === 'signin') { api.stop(); deps.signIn(); return }
        if (reply.kind === 'gone') { api.stop(); return }
        if (reply.kind === 'failed') return   // одиночный сбой — следующий опрос
        if (jobId === deps.job()) deps.apply(reply.data)
      } catch {
        // Сеть моргнула — следующий опрос.
      } finally {
        polling = false
      }
    },

    /** Новый прогон: опрос прошлого стоп, его дорезка забыта. */
    reset() {
      api.stop()
      current = null
      states.clear()
    },
  }
  return api
}

export type ClipExtension = ReturnType<typeof createClipExtension>
