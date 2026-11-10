// @vitest-environment node
import { expect, it } from 'vitest'
import { createRunFlags, runFlagsOf } from './runFlags'

it('a settled run reads its kind from the last reply', () => {
  expect(runFlagsOf(null)).toEqual({ settled: true, comparison: false, sequential: false, single: false, union: false })
  expect(runFlagsOf({ comparison: 1, sequential: 'yes', single_clip: true, ranking_groups: { mode: 'chat_ml_union' } }))
    .toEqual({ settled: true, comparison: true, sequential: true, single: true, union: true })
  expect(runFlagsOf({ ranking_groups: { mode: 'chat_only' } }).union).toBe(false)
  expect(runFlagsOf({ ranking_groups: null }).union).toBe(false)
})

it('settling and a new start replace all flags at once', () => {
  const run = createRunFlags()
  expect(run.settled).toBe(false)
  run.settle({ sequential: true })
  expect([run.settled, run.sequential, run.union]).toEqual([true, true, false])
  const settled = run.getSnapshot()
  expect(Object.isFrozen(settled)).toBe(true)
  run.settle({ ranking_groups: { mode: 'chat_ml_union' } })
  expect([run.sequential, run.union], 'the next settle does not keep old flags').toEqual([false, true])
  run.reset()
  expect(run.getSnapshot()).toEqual({ settled: false, comparison: false, sequential: false, single: false, union: false })
})
