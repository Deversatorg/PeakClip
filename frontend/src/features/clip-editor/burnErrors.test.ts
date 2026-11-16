// @vitest-environment node
import { expect, it } from 'vitest'
import { burnErrorText, workRefusalText } from './burnErrors'

// Тексты отказов работы с клипом. Перенесено из legacy.burnErrors.test.ts
// (порция 5.6.3); старый код против нового на случайных ошибках — срез 16 стенда.

const keyOnly = (key: string) => key

it.each([
  [503, 'admission-busy', 'render_queue_full', 'js_render_queue_full'],
  [503, 'admission-busy', 'render_already_queued', 'js_render_already_queued'],
  [503, 'admission-busy', 'render_queue_unavailable', 'js_render_queue_unavailable'],
  [503, 'busy', 'render_queue_unavailable', 'js_render_queue_unavailable'],
  [404, 'busy', 'render_result_unavailable', 'js_render_result_unavailable'],
  // P fee811e / e929ede: отказы, не зависящие от действия.
  [402, '', 'storage', 'quota_storage_empty'],
  [429, '', 'rate', 'js_ops_err_rate'],
  [503, '', 'pilot_paused', 'js_pilot_paused'],
  [503, '', 'disk_space_low', 'js_disk_space_low'],
  [401, '', 'x', 'auth_err_session_expired'],
  [404, '', 'x', 'js_burn_err_gone'],
  // 404 без «busy» — файла нет, а не потерянный результат очереди (до 6.6г-г2 — только срез 16).
  [404, 'render-failed', 'x', 'js_burn_err_gone'],
  [500, '', 'x', 'js_burn_err_encode'],
  [0, '', 'x', 'js_burn_err_net'],
] as const)('burn error %i/%s/%s uses %s', (status, errorType, message, expected) => {
  expect(burnErrorText({ status, errorType, message }, keyOnly)).toBe(expected)
})

it('a stuck wait and a 400 keep their own words; other statuses keep the message', () => {
  expect(burnErrorText({ errorType: 'stuck', message: 'очередь не движется', status: 503 }, keyOnly)).toBe('очередь не движется')
  expect(burnErrorText({ status: 400, message: 'Название пустое' }, keyOnly)).toBe('Название пустое')
  expect(burnErrorText({ status: 418, message: 'teapot' }, keyOnly)).toBe('teapot')
  expect(workRefusalText({ status: 500 }, keyOnly)).toBeNull()
  expect(workRefusalText(null, keyOnly)).toBeNull()
})
