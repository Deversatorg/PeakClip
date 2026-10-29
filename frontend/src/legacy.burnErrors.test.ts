// @vitest-environment node
import { expect, it } from 'vitest'
import { sliceLegacy } from './test/legacySlice'

interface BurnErrorScope {
  burnErrorText: (error: { status: number; errorType: string; message: string }, tr: object) => string
}

const scope = sliceLegacy<BurnErrorScope>(['burnErrorText'], {
  t: (_tr: object, key: string) => key,
})

it.each([
  [503, 'admission-busy', 'render_queue_full', 'js_render_queue_full'],
  [503, 'admission-busy', 'render_already_queued', 'js_render_already_queued'],
  [503, 'admission-busy', 'render_queue_unavailable', 'js_render_queue_unavailable'],
  [503, 'busy', 'render_queue_unavailable', 'js_render_queue_unavailable'],
  [404, 'busy', 'render_result_unavailable', 'js_render_result_unavailable'],
] as const)('burn error %i/%s/%s uses %s', (status, errorType, message, expected) => {
  expect(scope.burnErrorText({ status, errorType, message }, {})).toBe(expected)
})
