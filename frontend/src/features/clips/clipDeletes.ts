/* Удаление клипа с «Отменить» (этап 5, порция 5.5в; вынесено из legacy.js без
   изменения поведения).

   Сервер удаляет навсегда (DELETE /api/jobs/{id}/clips/{ключ}); «передумать»
   живёт здесь: клип исчезает из колоды сразу, а запрос уходит через delay
   после нажатия. «Отменить» в эти секунды не шлёт его вовсе — поэтому и
   уход со страницы до срока досылает удаление сразу. Удаление принадлежит тому,
   кто нажал: сменился человек — запрос не уходит, а ответ на ушедший молчит.

   Ключ клипа — серверный (uid, у старых прогонов — имя файла), а здесь перед
   ним стоит прогон: имя файла у двух прогонов одной записи совпадает.
   Окно клипа (открыть следующий, закрыть) и фокус — на странице. */

import type { ClipDeleteReply } from '../../shared/api/clipOps'

export interface ClipToastHandle { remove(): void }

export interface ClipDeleteDeps {
  /** Прогон на экране сейчас. */
  job(): string | null
  delay: number
  setTimer(fn: () => unknown, ms: number): unknown
  clearTimer(timer: unknown): void
  deleteClip(jobId: string, serverKey: string): Promise<ClipDeleteReply>
  toast(text: string, options: { undoKey?: string; error?: boolean }): ClipToastHandle
  /** Текст словаря страницы. */
  text(key: string, fallback: string): string
  refusal(code: unknown): string
  /** Перерисовать колоду по последнему ответу: скрытые и удалённые не видны. */
  rerender(): void
  /** Клип удалён на сервере: убрать его из последнего ответа. */
  drop(serverKey: string): void
  signIn(): void
}

interface PendingDelete {
  timer: unknown
  toast: ClipToastHandle
  jobId: string
  serverKey: string
  sent: boolean
}

export function createClipDeletes(deps: ClipDeleteDeps) {
  const pending = new Map<string, PendingDelete>()  // «прогон:ключ» → таймер и «Отменить»
  const gone = new Set<string>()                     // «прогон:ключ» удалённых на сервере
  let owner: string | undefined                      // отпечаток вошедшего (ownerTag); undefined — ещё не известен
  let disposed = false

  async function commit(pkey: string, jobId: string, serverKey: string) {
    const waiting = pending.get(pkey)
    if (!waiting || waiting.sent) return   // успели отменить или запрос уже ушёл
    waiting.sent = true
    const by = owner
    const reply = await deps.deleteClip(jobId, serverKey)
    pending.delete(pkey)
    waiting.toast.remove()
    if (disposed) {
      if (reply.kind === 'gone') gone.add(pkey)
      return
    }
    // Пока шёл запрос, вошёл другой человек: отказ про чужой клип и окно входа
    // ему ни к чему.
    if (by !== owner) {
      if (reply.kind === 'gone') gone.add(pkey)
      return
    }
    const here = jobId === deps.job()

    // Клипа на сервере больше нет — удалён сейчас или раньше, из другой вкладки:
    // цель достигнута.
    if (reply.kind === 'gone') {
      gone.add(pkey)
      if (here) {
        deps.drop(serverKey)
        deps.rerender()
      }
      return
    }

    // Не удалён — клип возвращается на место, а причина — в сообщении.
    if (here) deps.rerender()
    if (reply.kind === 'signin') { deps.signIn(); return }
    const code = await reply.readCode()
    if (!disposed) deps.toast(deps.refusal(code), { error: true })
  }

  return {
    /** Ожидающие запроса — для clipHidden. */
    pending: pending as ReadonlyMap<string, unknown>,
    /** Удалённые на сервере — для clipHidden и «Все клипы удалены». */
    gone: gone as ReadonlySet<string>,
    /** Клип этого прогона уже удаляется или удалён: второго запроса не будет. */
    busy(serverKey: string): boolean {
      const pkey = deps.job() + ':' + serverKey
      return pending.has(pkey) || gone.has(pkey)
    },
    /** Клип скрыт сразу, «Отменить» на delay, затем запрос. */
    start(serverKey: string) {
      if (disposed) return
      const jobId = deps.job()
      const pkey = jobId + ':' + serverKey
      const toast = deps.toast(deps.text('js_clip_deleted', 'Клип удалён'), { undoKey: pkey })
      const timer = deps.setTimer(() => commit(pkey, jobId as string, serverKey), deps.delay)
      pending.set(pkey, { timer, toast, jobId: jobId as string, serverKey, sent: false })
      deps.rerender()
    },
    /** «Отменить»: клип возвращается. Ответ — ключ клипа, если он в этом прогоне; иначе ''. */
    undo(pkey: string): string {
      const waiting = pending.get(pkey)
      if (!waiting) return ''
      deps.clearTimer(waiting.timer)
      pending.delete(pkey)
      waiting.toast.remove()
      const sep = pkey.indexOf(':')
      if (pkey.slice(0, sep) !== deps.job()) return ''
      deps.rerender()
      return pkey.slice(sep + 1)
    },
    /** Первый известный отпечаток вошедшего; уже известный не меняется. */
    knowOwner(next: string | undefined) {
      if (owner === undefined) owner = next
    },
    /* Сменился человек — запросы не уходят: с новой сессией сервер откажет, а
       отказ про чужой клип увидел бы уже другой. Тот же человек после
       повторного входа — не смена. true — ожидавшие удаления сняты. */
    setOwner(next: string | undefined): boolean {
      const changed = owner !== undefined && next !== owner
      owner = next
      if (!changed || !pending.size) return false
      for (const waiting of pending.values()) {
        deps.clearTimer(waiting.timer)
        waiting.toast.remove()
      }
      pending.clear()
      return true
    },
    /** Leaving the page ends the undo window and sends unsent deletes once. */
    dispose(): void {
      if (disposed) return
      disposed = true
      for (const waiting of pending.values()) {
        deps.clearTimer(waiting.timer)
        waiting.toast.remove()
        if (!waiting.sent) void commit(`${waiting.jobId}:${waiting.serverKey}`, waiting.jobId, waiting.serverKey)
      }
      pending.clear()
    },
  }
}

export type ClipDeletes = ReturnType<typeof createClipDeletes>
