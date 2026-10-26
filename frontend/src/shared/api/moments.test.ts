// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest'
import { fetchMoments } from './moments'

// Запрос свободных моментов. fetch подменён и отдаёт ответы из эталонов
// frontend/test/fixtures/api/m/clips/get__jobs.job_id.moments__* (сняты с M
// 2026-10-26): каждый сценарий проходит через модуль.

interface Fixture {
  meta: { route: string; scenario: string }
  request: { path: string }
  response: { status: number; body: unknown }
}

const files = import.meta.glob('../../../test/fixtures/api/m/clips/get__jobs.job_id.moments__*.json', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>
const fixtures = new Map(Object.values(files).map((text) => {
  const f = JSON.parse(text) as Fixture
  return [f.meta.scenario, f]
}))
const fixture = (name: string): Fixture => {
  const f = fixtures.get(name)
  if (!f) throw new Error(`Нет эталона moments: ${name}`)
  return f
}

const urls: string[] = []
function serve(reply: () => Response | Promise<Response>): void {
  urls.length = 0
  vi.stubGlobal('fetch', async (url: string) => {
    urls.push(url)
    return reply()
  })
}
const answer = (f: Fixture) => new Response(JSON.stringify(f.response.body), {
  status: f.response.status, headers: { 'content-type': 'application/json' },
})

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

it('эталоны сняты для всех ожидаемых сценариев', () => {
  expect([...fixtures.keys()].sort()).toEqual(['comparison', 'not_found', 'ok', 'ok_busy', 'single_clip', 'unauthorized'])
})

it('ok: список моментов в порядке сервера, адрес — из эталона', async () => {
  const f = fixture('ok')
  serve(() => answer(f))
  const reply = await fetchMoments('job-1')
  expect(urls).toEqual([f.request.path.replace('<uuid:1>', 'job-1')])
  expect(reply.kind).toBe('ok')
  if (reply.kind !== 'ok') return
  expect(reply.moments.map((m) => m.candidate_id)).toEqual(['c4', 'c5', 'c6', 'c7', 'c8'])
  expect(reply.moments[0]).toMatchObject({ time: '0:20:00', event_seconds: 1210, strength: 96, chat: [] })
})

it('ok_busy: занятого дорезкой момента в списке нет', async () => {
  serve(() => answer(fixture('ok_busy')))
  const reply = await fetchMoments('job-1')
  expect(reply.kind === 'ok' && reply.moments.map((m) => m.candidate_id)).toEqual(['c5', 'c6', 'c7', 'c8'])
})

it('single_clip: у готового Twitch Clip список пуст', async () => {
  serve(() => answer(fixture('single_clip')))
  expect(await fetchMoments('job-1')).toEqual({ kind: 'ok', moments: [] })
})

it('401 — войти; 404 и 409 — отказ со статусом', async () => {
  serve(() => answer(fixture('unauthorized')))
  expect(await fetchMoments('job-1')).toEqual({ kind: 'signin' })
  serve(() => answer(fixture('not_found')))
  expect(await fetchMoments('job-1')).toEqual({ kind: 'failed', status: 404 })
  serve(() => answer(fixture('comparison')))
  expect(await fetchMoments('job-1')).toEqual({ kind: 'failed', status: 409 })
})

it('обрыв сети и тело не в JSON — отказ, страница не падает', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  serve(() => Promise.reject(new TypeError('offline')))
  expect(await fetchMoments('job-1')).toEqual({ kind: 'failed', status: 0 })
  serve(() => new Response('<html>', { status: 200 }))
  expect(await fetchMoments('job-1')).toEqual({ kind: 'failed', status: 200 })
})

it('id прогона кодируется в адресе', async () => {
  serve(() => answer(fixture('ok')))
  await fetchMoments('a/b c')
  expect(urls).toEqual(['/api/jobs/a%2Fb%20c/moments'])
})
