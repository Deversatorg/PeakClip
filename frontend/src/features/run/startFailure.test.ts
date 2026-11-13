// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { fixturesOf } from '../../test/fakeApi'
import { startFailure } from './startFailure'
import type { StartReply } from '../../shared/api/jobs'

const refused = (status: number, detail: unknown, retryAfter: number | null = null): StartReply => ({
  kind: 'refused', status, detail,
  code: typeof detail === 'string' ? detail : detail && typeof detail === 'object' && 'code' in detail
    ? String(detail.code) : null,
  retryAfter,
})

describe('решение по отказу запуска', () => {
  it('разбирает все эталоны отказов M без потери сообщений', () => {
    for (const f of fixturesOf('POST /api/jobs')) {
      if (f.response.status < 400) continue
      const body = f.response.body as { detail?: unknown }
      const decision = startFailure(refused(f.response.status, body?.detail))
      if (f.response.status === 401) expect(decision.action).toBe('signin')
      else if (f.response.status === 409) expect(decision.action).toBe('resume')
      else if (f.meta.scenario === 'email_not_verified')
        expect(decision).toMatchObject({ action: 'show', key: 'auth_err_unverified', resend: true })
      else if (f.response.status === 402) expect(decision).toMatchObject({ action: 'show', quota: true })
      else expect(decision.action).toBe('show')
    }
  })
  it.each([
    [503, 'pilot_paused', 'js_pilot_paused'],
    [503, 'disk_space_low', 'js_disk_space_low'],
    [503, 'queue_full', 'js_render_queue_full'],
    [503, 'queue_unavailable', 'js_render_queue_unavailable'],
    [402, { code: 'storage_exhausted' }, 'js_start_storage_exhausted'],
    [400, { code: 'source_window_empty' }, 'js_start_source_window_empty'],
  ] as const)('%s %j', (status, detail, key) => {
    expect(startFailure(refused(status, detail))).toMatchObject({ action: 'show', key })
  })
  it('429 с Retry-After сообщает срок; без заголовка сохраняет текст M', () => {
    expect(startFailure(refused(429, 'Слишком часто', 30)))
      .toMatchObject({ action: 'show', key: 'js_start_retry_after', retryAfter: 30 })
    expect(startFailure(refused(429, 'Слишком часто')))
      .toMatchObject({ action: 'show', detail: 'Слишком часто' })
  })
  it('список 422 и потерянный ответ дают безопасный текст', () => {
    expect(startFailure(refused(422, [{ loc: ['body', 'url'] }]))).toMatchObject({
      key: 'js_start_invalid_body', fallback: 'Сервер не принял параметры. Проверьте поля и попробуйте снова.',
    })
    expect(startFailure(refused(503, 'constructor'))).toMatchObject({ action: 'show', detail: 'constructor' })
    expect(startFailure({ kind: 'lost', reason: 'body', status: 202 })).toMatchObject({ key: 'err_start' })
    expect(startFailure({ kind: 'lost', reason: 'network', status: 0 })).toMatchObject({ key: 'err_offline' })
  })
})
