// @vitest-environment node
import { expect, it } from 'vitest'
import { sliceLegacy } from './test/legacySlice'
import { burnErrorText as burnErrorTextOf, workRefusalText as workRefusalTextOf } from './features/clip-editor/burnErrors'

interface BurnErrorScope {
  sayIn: unknown
  workRefusalText: unknown
  burnErrorText: (error: { status: number; errorType: string; message: string }, tr: object) => string
}

// С 5.6.2 тексты — features/clip-editor/burnErrors, legacy.js переводит через sayIn.
const scope = sliceLegacy<BurnErrorScope>(['sayIn', 'workRefusalText', 'burnErrorText'], {
  t: (_tr: object, key: string) => key, workRefusalTextOf, burnErrorTextOf,
})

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
] as const)('burn error %i/%s/%s uses %s', (status, errorType, message, expected) => {
  expect(scope.burnErrorText({ status, errorType, message }, {})).toBe(expected)
})
