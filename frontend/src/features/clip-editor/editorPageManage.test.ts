// @vitest-environment jsdom
import { afterEach, expect, test, vi } from 'vitest'
import { deckStore } from '../clips/deckStore'
import { createEditorPageManage } from './editorPageManage'
import type { EditorPageContext } from './editorPageContext'

afterEach(() => {
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

test('page management uses the current run for delete, undo and account rerender', () => {
  document.body.innerHTML = '<div id="clipDeck"></div>'
  const events: unknown[][] = []
  const clips = [{ uid: 'u1' }]
  const snapshot = { jobId: 'job-1', clips, partial: true }
  const deletes = {
    pending: new Set<string>(), gone: new Set<string>(),
    busy: vi.fn(() => false),
    start: vi.fn((key: string) => events.push(['start', key])),
    undo: vi.fn(() => 'u1'),
    setOwner: vi.fn(() => true),
  }
  const stage = { leave: vi.fn((key: string) => events.push(['leave', key])), current: vi.fn(() => null) }
  vi.spyOn(deckStore, 'neighbour').mockReturnValue('u2')
  vi.spyOn(deckStore, 'focus').mockImplementation(key => { events.push(['focus', key]) })
  const renderClips = vi.fn((next: unknown, partial: unknown) => events.push(['render', next, partial]))
  const page = {
    provider: { stageManage: { setVisibility: vi.fn(), setBusy: vi.fn() } },
    run: { snapshot, flags: {
      settled: true, comparison: false, union: false, single: false, sequential: false,
    } },
    actions: { editorOperations: { clipDeletes: deletes, clipExtension: {} },
      stage, momentsPanel: {} },
    view: { session: { getSnapshot: () => ({ selectedKey: null }) } },
  } as unknown as EditorPageContext
  const manage = createEditorPageManage(page, {
    element: id => document.getElementById(id),
    currentTr: () => ({}),
    t: (_tr, _key, fallback) => fallback,
    tk: (_key, fallback) => fallback,
    stageCard: () => null,
    renderClips,
    openStage: vi.fn(),
  })
  manage.setServiceMode(true)

  manage.requestClipDelete('u1', true)
  manage.undoClipDelete('job-1:u1')
  snapshot.clips = [{ uid: 'new' }]
  manage.setDeleteOwner('account-2')

  expect(events).toEqual([
    ['leave', 'u1'], ['start', 'u1'], ['focus', 'u2'],
    ['focus', 'u1'], ['render', snapshot.clips, true],
  ])
  expect(deletes.undo).toHaveBeenCalledWith('job-1:u1')
  expect(deletes.setOwner).toHaveBeenCalledWith('account-2')
})
