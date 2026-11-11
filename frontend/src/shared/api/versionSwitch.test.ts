// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest'
import { VERSION_SWITCH_PATH, switchClipVersion } from './versionSwitch'

// Переключение версии. fetch подменён и отдаёт ответы из эталонов
// frontend/test/fixtures/api/m/versions/ (шаг 7б): каждый сценарий маршрута
// switch-version проходит через модуль. Что страница делает с исходом —
// применение к карточкам, сверка с прогоном (P08), подписи — проверяют
// legacy.versionSwitch.test.ts и браузерные сценарии версий.

interface Fixture {
  meta: { route: string; scenario: string }
  request: { body: { clip_url: string; version_id: string } | unknown }
  response: { status: number; body: unknown }
}

const files = import.meta.glob('../../../test/fixtures/api/m/versions/*.json', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>
const switches = Object.values(files).map((text) => JSON.parse(text) as Fixture)
  .filter((f) => f.meta.route === 'POST /api/clips/switch-version')

const calls: { url: string; init: RequestInit | undefined }[] = []

function answer(response: Response | Error) {
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init })
    if (response instanceof Error) throw response
    return response
  }))
}

afterEach(() => {
  calls.length = 0
  vi.unstubAllGlobals()
})

it('covers every captured switch-version scenario', () => {
  expect(switches.map((f) => f.meta.scenario).sort()).toEqual([
    'email_not_verified', 'empty_url', 'foreign_folder', 'invalid_body', 'missing_file', 'missing_version',
    'render_pending', 'same_version', 'to_burn_version', 'to_original', 'unauthorized', 'unknown_version',
  ])
})

it.each(switches.map((f) => [f.meta.scenario, f] as const))('%s', async (_scenario, fixture) => {
  answer(new Response(JSON.stringify(fixture.response.body), { status: fixture.response.status }))
  const reply = await switchClipVersion('/files/run/clip%201.mp4', 'v2')
  expect(calls).toHaveLength(1)
  expect(calls[0]!.url).toBe(VERSION_SWITCH_PATH)
  expect(calls[0]!.init).toMatchObject({ method: 'POST', headers: { 'Content-Type': 'application/json' } })
  expect(JSON.parse(calls[0]!.init!.body as string)).toEqual({ clip_url: '/files/run/clip 1.mp4', version_id: 'v2' })
  const { status, body } = fixture.response
  if (status >= 200 && status < 300) {
    expect(reply).toEqual({ kind: 'switched', data: body })
  } else {
    expect(reply).toEqual({ kind: 'refused', status, detail: (body as { detail?: unknown }).detail })
  }
})

it('treats a lost answer as unknown: network error, 5xx, unreadable or null body', async () => {
  answer(new TypeError('Failed to fetch'))
  expect(await switchClipVersion('/files/a.mp4', 'v1')).toEqual({ kind: 'lost', status: null })
  answer(new Response(JSON.stringify({ detail: 'boom' }), { status: 502 }))
  expect(await switchClipVersion('/files/a.mp4', 'v1')).toEqual({ kind: 'lost', status: 502, detail: 'boom' })
  answer(new Response(JSON.stringify({ error: 'x' }), { status: 503 }))
  expect(await switchClipVersion('/files/a.mp4', 'v1')).toEqual({ kind: 'lost', status: 503 })
  answer(new Response('<html>proxy</html>', { status: 200 }))
  expect(await switchClipVersion('/files/a.mp4', 'v1')).toEqual({ kind: 'lost', status: 200 })
  answer(new Response('null', { status: 404 }))
  expect(await switchClipVersion('/files/a.mp4', 'v1')).toEqual({ kind: 'lost', status: 404 })
})

it('treats a link that cannot be decoded as a lost answer without sending it', async () => {
  answer(new Response('{}', { status: 200 }))
  expect(await switchClipVersion('/files/%E0%A4%A.mp4', 'v1')).toEqual({ kind: 'lost', status: null })
  expect(calls).toEqual([])
})
