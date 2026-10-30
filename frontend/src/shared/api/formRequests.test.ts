// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { fetchMe, fetchQuota, fetchClipInfo } from './account'
import { fetchHealth, fetchHealthResponse } from './health'
import { fetchModelStatus } from './modelStatus'
import { fetchSourceInfo, fetchSourceInfoResponse, sourceRetryAfter } from './sourceInfo'
import type { SourcePlatform } from './sourceInfo'
import { fixturesOf, respond, serve } from '../../test/fakeApi'

const platforms = ['youtube', 'twitch', 'kick', 'twitch_clip'] as const
const routeOf = (p: SourcePlatform) => p === 'twitch_clip' ? 'GET /api/twitch/clip-info' : `GET /api/${p}/info`

describe('б2: настоящие эталоны маршрутов формы', () => {
  for (const f of fixturesOf('GET /api/health')) it(`health: ${f.meta.scenario}`, async () => {
    serve(() => respond(f))
    expect(await fetchHealthResponse()).toEqual({ ok: true, status: 200, data: f.response.body })
    expect(await fetchHealth()).toEqual({ kind: 'confirmed', data: { ...f.response.body as object, pilotPaused: false } })
    expect(await fetchHealth(true)).toMatchObject({ kind: 'unconfirmed', reason: 'body' })
  })
  for (const f of fixturesOf('GET /api/model/status')) it(`model: ${f.meta.scenario}`, async () => {
    const calls = serve(() => respond(f))
    const track = f.request.query.track as 'active' | 'staged_v3'
    const headers = { 'X-Peakclip-Dev': '1' }
    expect(await fetchModelStatus(track, headers)).toEqual(f.response.status === 200 ? f.response.body : {})
    expect(calls).toEqual([{ url: `/api/model/status?track=${encodeURIComponent(track)}`, init: { headers } }])
  })
  for (const f of fixturesOf('GET /api/auth/me')) it(`me: ${f.meta.scenario}`, async () => {
    const calls = serve(() => respond(f))
    expect(await fetchMe()).toEqual({ status: f.response.status, data: f.response.status === 200 ? f.response.body : null })
    expect(await fetchMe(true)).toEqual({ status: f.response.status, data: null })
    expect(calls.every(c => c.url === '/api/auth/me' && c.init === undefined)).toBe(true)
  })
  for (const f of fixturesOf('GET /api/account/quota')) it(`quota: ${f.meta.scenario}`, async () => {
    const calls = serve(() => respond(f))
    const headers = { 'X-Peakclip-Dev': '1' }
    expect(await fetchQuota(headers)).toEqual(f.response.status === 200 ? f.response.body : null)
    expect(calls).toEqual([{ url: '/api/account/quota', init: { headers } }])
  })
  for (const p of platforms) for (const f of fixturesOf(routeOf(p))) it(`${p}: ${f.meta.scenario}`, async () => {
    const calls = serve(() => respond(f))
    const url = f.request.query.url ?? 'ссылка &?/#'
    const ok = f.response.status === 200
    expect(await fetchSourceInfoResponse(p, url)).toEqual({ ok, status: f.response.status, data: ok ? f.response.body : null })
    expect(await fetchSourceInfoResponse(p, url, true)).toEqual({ ok, status: f.response.status, data: f.response.body })
    expect(await fetchSourceInfo(p, url)).toMatchObject(ok ? { kind: 'ok', data: f.response.body }
      : { kind: f.response.status === 401 ? 'unverified' : 'error', status: f.response.status })
    if (p === 'twitch_clip') expect(await fetchClipInfo(url)).toEqual(ok ? f.response.body : null)
    expect(calls.every(c => c.url === `${f.request.path}?url=${encodeURIComponent(url)}` && c.init === undefined)).toBe(true)
  })
})

describe('health: неподтверждённое здоровье не разрешает запуск', () => {
  it.each([null, [], {}, { ok: 'true' }, { ok: 1 }, { ok: true, pilotPaused: null }, { ok: true, pilotPaused: 'false' }])('неверное тело %j', async body => {
    serve(() => Response.json(body))
    expect(await fetchHealth()).toMatchObject({ kind: 'unconfirmed', reason: 'body' })
  })
  it.each([true, false])('подтверждённый ответ ok=%s, пауза P', async ok => {
    serve(() => Response.json({ ok, pilotPaused: true }))
    expect(await fetchHealth(true)).toEqual({ kind: 'confirmed', data: { ok, pilotPaused: true } })
  })
  it('не-OK с положительным телом не подтверждает здоровье; legacy получает прежнее тело', async () => {
    serve(() => Response.json({ ok: true }, { status: 503 }))
    expect(await fetchHealth()).toMatchObject({ kind: 'unconfirmed', reason: 'status', status: 503 })
    expect(await fetchHealthResponse()).toEqual({ ok: false, status: 503, data: { ok: true } })
  })
  it('HTML и обрыв сети', async () => {
    serve(() => new Response('<html>'))
    expect(await fetchHealth()).toMatchObject({ kind: 'unconfirmed', reason: 'body' })
    serve(() => { throw new TypeError('offline') })
    expect(await fetchHealth()).toMatchObject({ kind: 'unconfirmed', reason: 'network' })
  })
})

describe('границы транспорта и контракты будущей формы (синтетические ответы)', () => {
  it.each([null, {}, { duration: 0 }, { duration: -1 }, { duration: '300' }])('источник без пригодной длительности: %j', async body => {
    serve(() => Response.json(body))
    expect(await fetchSourceInfo('youtube', 'x')).toMatchObject({ kind: 'error', reason: 'body' })
  })
  it.each([401, 403, 429, 503])('отказ %s распознаётся даже без JSON', async status => {
    serve(() => new Response('<html>', { status }))
    expect(await fetchSourceInfo('youtube', 'x')).toEqual(status < 429
      ? { kind: 'unverified', status }
      : { kind: status === 429 ? 'limited' : 'busy', status, retryAfter: status === 429 ? 60 : 10 })
  })
  it('P b732e9c: 403 «почта не подтверждена» передаёт свой код', async () => {
    serve(() => Response.json({ detail: 'email_not_verified' }, { status: 403 }))
    expect(await fetchSourceInfo('youtube', 'x')).toEqual({ kind: 'unverified', status: 403, detail: 'email_not_verified' })
  })
  it.each([[null, 60], ['0', 0], [' 12 ', 12], ['99999999', 3600], ['-1', 60], ['1.5', 60], ['Wed, 21 Oct 2026 07:28:00 GMT', 60]])('Retry-After %s', (raw, expected) => {
    expect(sourceRetryAfter(raw as string | null, 60)).toBe(expected)
  })
  it('передаёт серверную задержку 429', async () => {
    serve(() => new Response('', { status: 429, headers: { 'Retry-After': '120' } }))
    expect(await fetchSourceInfo('kick', 'x')).toEqual({ kind: 'limited', status: 429, retryAfter: 120 })
  })
  it('statusOnly не читает зависшее тело /me', async () => {
    serve(() => new Response(new ReadableStream(), { status: 401 }))
    expect(await fetchMe(true)).toEqual({ status: 401, data: null })
  })
  it('ошибки сети не превращаются в гостя или пустую квоту внутри транспорта', async () => {
    serve(() => { throw new TypeError('offline') })
    await expect(fetchMe()).rejects.toThrow('offline')
    await expect(fetchQuota()).rejects.toThrow('offline')
    await expect(fetchModelStatus('active')).rejects.toThrow('offline')
    expect(await fetchSourceInfo('youtube', 'x')).toMatchObject({ kind: 'error', reason: 'network' })
  })
  it('legacy не читает тело отказа квоты/модели; читает его только в YouTube-preview', async () => {
    serve(() => new Response('<html>', { status: 500 }))
    expect(await fetchQuota()).toBeNull()
    expect(await fetchModelStatus('staged_v3')).toEqual({})
    expect((await fetchSourceInfoResponse('youtube', 'x')).data).toBeNull()
    await expect(fetchSourceInfoResponse('youtube', 'x', true)).rejects.toBeInstanceOf(SyntaxError)
  })
})
