// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest'
import { deleteFootageItem, footageItemPath, footagePreparePath, prepareFootageItem } from './footageRequests'

// Подготовка и удаление ролика вставки. fetch подменён и отдаёт ответы из
// эталонов frontend/test/fixtures/api/m/footage/ (шаг 6в): каждый сценарий
// этих двух маршрутов проходит через модуль. Что страница делает с ответом —
// статус, выбор во всех карточках, библиотека — проверяет браузерный сценарий
// test_music_footage_browser.cjs.

interface Fixture {
  meta: { route: string; scenario: string }
  request: { method: string; path: string }
  response: { status: number; body: unknown }
}

const files = import.meta.glob('../../../test/fixtures/api/m/footage/*.json', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>
const fixtures = Object.values(files).map((text) => JSON.parse(text) as Fixture)
const named = (route: string): [string, Fixture][] =>
  fixtures.filter((f) => f.meta.route === route).map((f) => [f.meta.scenario, f])

const PREPARE = 'POST /api/footage/{item_id}/prepare'
const DELETE = 'DELETE /api/footage/{item_id}'

const calls: { url: string; init: RequestInit | undefined }[] = []

function answer(response: Response | Error) {
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init })
    if (response instanceof Error) throw response
    return response
  }))
}

const replyOf = (f: Fixture) => new Response(JSON.stringify(f.response.body), { status: f.response.status })

afterEach(() => {
  calls.length = 0
  vi.unstubAllGlobals()
})

it('covers every captured scenario of both routes', () => {
  expect(named(PREPARE).map(([name]) => name).sort())
    .toEqual(['email_not_verified', 'not_found', 'own_ready', 'preset_disabled', 'unauthorized'])
  expect(named(DELETE).map(([name]) => name).sort()).toEqual(['foreign', 'not_found', 'ok', 'unauthorized'])
})

it.each(named(PREPARE))('prepare, %s', async (scenario, fixture) => {
  answer(replyOf(fixture))
  const reply = await prepareFootageItem('item 1/ä')
  expect(calls).toEqual([{ url: footagePreparePath('item 1/ä'), init: { method: 'POST' } }])
  expect(calls[0]!.url).toBe('/api/footage/item%201%2F%C3%A4/prepare')
  if (scenario === 'own_ready') {
    const body = fixture.response.body as { duration: unknown; has_audio: unknown }
    expect(reply).toEqual({ kind: 'ready', duration: body.duration, hasAudio: !!body.has_audio })
  } else {
    // Код отказа доходит до страницы (P e736932): пауза и занятые ролики объясняются.
    expect(reply).toEqual({ kind: 'failed', detail: (fixture.response.body as { detail?: unknown } | null)?.detail })
  }
})

it('prepare fails on a network error, a body that is not JSON and a JSON null', async () => {
  answer(new TypeError('Failed to fetch'))
  expect(await prepareFootageItem('a')).toEqual({ kind: 'failed' })
  answer(new Response('<html>proxy</html>', { status: 502 }))
  expect(await prepareFootageItem('a')).toEqual({ kind: 'failed', detail: undefined })
  answer(new Response('null', { status: 200 }))
  expect(await prepareFootageItem('a')).toEqual({ kind: 'failed' })
  answer(new Response('', { status: 200 }))
  expect(await prepareFootageItem('a')).toEqual({ kind: 'ready', duration: undefined, hasAudio: false })
})

it.each(named(DELETE))('delete, %s', async (scenario, fixture) => {
  answer(replyOf(fixture))
  const detail = (fixture.response.body as { detail?: unknown } | null)?.detail
  expect(await deleteFootageItem('own 1')).toEqual(scenario === 'ok' ? { ok: true } : { ok: false, detail })
  expect(calls).toEqual([{ url: footageItemPath('own 1'), init: { method: 'DELETE' } }])
  expect(calls[0]!.url).toBe('/api/footage/own%201')
})

it('delete reports a network error as not deleted', async () => {
  answer(new TypeError('Failed to fetch'))
  expect(await deleteFootageItem('own-1')).toEqual({ ok: false })
})

it('P 5e1a19d / e736932: refusal codes reach the page', async () => {
  answer(Response.json({ detail: 'footage_render_busy' }, { status: 409 }))
  expect(await deleteFootageItem('own-1')).toEqual({ ok: false, detail: 'footage_render_busy' })
  answer(Response.json({ detail: 'footage_busy' }, { status: 503 }))
  expect(await prepareFootageItem('a')).toEqual({ kind: 'failed', detail: 'footage_busy' })
})
