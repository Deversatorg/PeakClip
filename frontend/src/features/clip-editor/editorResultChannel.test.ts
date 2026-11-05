// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { createEditorResultChannel, type ResultsPort } from './editorResultChannel'

const renderer = (): ResultsPort => ({ reset: vi.fn(), snapshot: vi.fn(), settle: vi.fn() })

it('replays a reset and latest result when recovery precedes the lazy editor', () => {
  const channel = createEditorResultChannel()
  channel.results.snapshot('old', { status: 'running' })
  channel.results.reset({ platform: 'twitch' })
  channel.results.snapshot('job-a', { status: 'running' })
  channel.results.snapshot('job-a', { status: 'done' })
  channel.results.settle('job-a', { status: 'done' })
  const view = renderer()
  channel.bind(view)
  expect(view.reset).toHaveBeenCalledOnce()
  expect(view.snapshot).toHaveBeenCalledOnce()
  expect(view.snapshot).toHaveBeenCalledWith('job-a', { status: 'done' })
  expect(view.settle).toHaveBeenCalledWith('job-a', { status: 'done' })
})

it('keeps pages separate and stale cleanup cannot unbind the replacement', () => {
  const first = createEditorResultChannel()
  const second = createEditorResultChannel()
  const oldView = renderer()
  const currentView = renderer()
  const stopOld = first.bind(oldView)
  first.bind(currentView)
  stopOld()
  first.results.snapshot('job-a', { status: 'running' })
  second.results.snapshot('job-b', { status: 'done' })
  expect(currentView.snapshot).toHaveBeenCalledWith('job-a', { status: 'running' })
  expect(oldView.snapshot).not.toHaveBeenCalled()
  expect(currentView.snapshot).toHaveBeenCalledOnce()
  const otherView = renderer()
  second.bind(otherView)
  expect(otherView.snapshot).toHaveBeenCalledWith('job-b', { status: 'done' })
})
