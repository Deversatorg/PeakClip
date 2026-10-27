/* Подмена fetch для тестов транспорта (решение 3.2 плана этапа 3: без MSW).

   Ответы берутся из эталонов frontend/test/fixtures/api/m/ (снято с M) по
   маршруту и сценарию. Сверх обычного vi.stubGlobal('fetch', …) умеет то, без
   чего не проверить сроки и отмену: тело, которое зависло после заголовков
   (hang), запрос, который не отвечает вовсе (stall), — оба кончаются по
   AbortSignal, как у настоящего fetch. Отложенный ответ тест делает сам:
   handler может вернуть промис, который он потом разрешит. */

import { vi } from 'vitest'

/** Эталон ответа (frontend/test/fixtures/api, формат — 40-api-responses.md, §5). */
export interface Fixture {
  meta: { id: string; route: string; scenario: string }
  request: {
    method: string
    path: string
    query: Record<string, string>
    headers: Record<string, string>
    body: unknown
  }
  response: { status: number; headers: Record<string, string>; body: unknown }
}

const files = import.meta.glob('../../test/fixtures/api/m/**/*.json', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>
const all = Object.values(files).map((text) => JSON.parse(text) as Fixture)

/** Все эталоны маршрута, например `POST /api/jobs`. */
export function fixturesOf(route: string): Fixture[] {
  return all.filter((f) => f.meta.route === route)
}

/** Эталон маршрута и сценария. */
export function fixture(route: string, scenario: string): Fixture {
  const found = fixturesOf(route).find((f) => f.meta.scenario === scenario)
  if (!found) throw new Error(`Нет эталона ${route} / ${scenario}`)
  return found
}

/** Адрес запроса из эталона для нашего id (в эталоне вместо id метка <uuid:1>); query — как в эталоне. */
export function addressOf(f: Fixture, id: string): string {
  const query = new URLSearchParams(f.request.query).toString()
  return f.request.path.replace('<uuid:1>', id) + (query ? `?${query}` : '')
}

/** Ответ эталона так, как его отдаёт fetch: статус, заголовки и тело; без тела — null. */
export function respond(f: Fixture): Response {
  const { status, headers, body } = f.response
  return new Response(body === null ? null : JSON.stringify(body), { status, headers })
}

/** Один вызов fetch: что и с чем. */
export interface Call {
  url: string
  init: RequestInit | undefined
}

class Stall {}
class Hang {
  status: number
  constructor(status: number) {
    this.status = status
  }
}

/** Ответа нет: запрос висит, пока его не отменят сигналом. */
export const stall = (): Stall => new Stall()
/** Заголовки пришли, тело зависло: чтение кончится ошибкой по сигналу. */
export const hang = (status = 200): Hang => new Hang(status)

type Answer = Response | Promise<Response> | Stall | Hang

function untilAborted(signal: AbortSignal | undefined): Promise<Response> {
  return new Promise((_resolve, reject) => {
    signal?.addEventListener('abort', () => reject(signal.reason), { once: true })
  })
}

function hangingBody(status: number, signal: AbortSignal | undefined): Response {
  const body = new ReadableStream({
    start(controller) {
      signal?.addEventListener('abort', () => controller.error(signal.reason), { once: true })
    },
  })
  return new Response(body, { status })
}

/** Подменить глобальный fetch. Возвращает журнал вызовов; handler решает, что ответить на каждый. */
export function serve(handler: (call: Call, index: number) => Answer): Call[] {
  const calls: Call[] = []
  vi.stubGlobal('fetch', (url: string, init?: RequestInit) => {
    const call: Call = { url, init }
    calls.push(call)
    const answer = handler(call, calls.length - 1)
    const signal = init?.signal ?? undefined
    if (answer instanceof Stall) return untilAborted(signal)
    if (answer instanceof Hang) return Promise.resolve(hangingBody(answer.status, signal))
    return Promise.resolve(answer)
  })
  return calls
}
