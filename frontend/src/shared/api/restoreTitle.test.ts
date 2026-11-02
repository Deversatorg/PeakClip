// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest'
import { RESTORE_TITLE_PATH, restoreClipTitle } from './restoreTitle'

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

it('posts the decoded clip and vertical links once', async () => {
  answer(Response.json({ title: 'Исходное', restored: true, versions: [] }))
  expect(await restoreClipTitle('/files/j/clip%20a.mp4', '/files/j/clip%20a_vertical.mp4'))
    .toEqual({ kind: 'restored', data: { title: 'Исходное', restored: true, versions: [] } })
  expect(calls).toHaveLength(1)
  expect(calls[0]?.url).toBe(RESTORE_TITLE_PATH)
  expect(JSON.parse(String(calls[0]?.init?.body))).toEqual({
    clip_url: '/files/j/clip a.mp4', vertical_url: '/files/j/clip a_vertical.mp4' })
  answer(Response.json({ title: 'x' }))
  await restoreClipTitle('/files/j/a.mp4', null)
  expect(JSON.parse(String(calls[1]?.init?.body)).vertical_url).toBeNull()
})

it.each([
  [409, { detail: 'Точки возврата нет' }],
  [429, { detail: 'rate' }],
  [401, { detail: 'Нужно войти' }],
])('refusal %s keeps its status and detail', async (status, body) => {
  answer(Response.json(body, { status }))
  expect(await restoreClipTitle('/files/j/a.mp4', null)).toEqual({ kind: 'refused', status, detail: body.detail })
})

it.each([
  ['network failure', new TypeError('offline'), null],
  ['5xx without a code', new Response('<html>', { status: 502 }), 502],
  ['unreadable 2xx', new Response('<html>', { status: 200 }), 200],
] as const)('%s is a lost reply: the server may have restored', async (_name, response, status) => {
  answer(response instanceof Error ? response : response.clone())
  expect(await restoreClipTitle('/files/j/a.mp4', null)).toEqual({ kind: 'lost', status })
})

it('a 5xx refusal code stays on the lost reply (P: the pause is named after the check)', async () => {
  answer(Response.json({ detail: 'pilot_paused' }, { status: 503 }))
  expect(await restoreClipTitle('/files/j/a.mp4', null)).toEqual({ kind: 'lost', status: 503, detail: 'pilot_paused' })
})

it('a malformed link is a lost reply, not a thrown error', async () => {
  answer(Response.json({}))
  expect(await restoreClipTitle('/files/%E0%A4%A.mp4', null)).toEqual({ kind: 'lost', status: null })
  expect(calls).toHaveLength(0)
})
