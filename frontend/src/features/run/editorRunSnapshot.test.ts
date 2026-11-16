// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { createEditorRunSnapshot } from './editorRunSnapshot'

it('keeps one snapshot object until a value changes and tells subscribers once per change', () => {
  const run = createEditorRunSnapshot()
  const listener = vi.fn()
  const stop = run.subscribe(listener)
  const empty = run.getSnapshot()
  expect(run.getSnapshot()).toBe(empty)

  run.setJob(null)
  expect(listener).not.toHaveBeenCalled()
  run.setJob('job-1')
  const clips = [{ uid: 'a' }, { clip: 'b.mp4' }]
  run.setClips(clips, true)
  run.setClips(clips, true)
  expect(listener).toHaveBeenCalledTimes(2)
  expect(run.getSnapshot()).toBe(run.getSnapshot())
  expect(run.clips, 'the server list is kept as sent').toBe(clips)
  expect([run.jobId, run.partial]).toEqual(['job-1', true])

  run.dropClip('b.mp4')
  expect(run.clips).toEqual([{ uid: 'a' }])
  expect(clips, 'dropping does not edit the list the server sent').toHaveLength(2)

  stop()
  run.reset()
  expect(listener).toHaveBeenCalledTimes(3)
  expect(run.getSnapshot()).toEqual({ jobId: null, clips: [], partial: false })
})
