import { expect, it, vi } from 'vitest'
import { createEditorPageActions, type LateActionPage, type LegacyActionPageApi } from './editorPageActions'
import { createEditorPageCards, type LatePage } from './editorPageCards'
import { createEditorProvider } from './editorProvider'
import { createPageText } from './editorPageText'

it('builds controllers before the legacy page API and requires it when results arrive', () => {
  const provider = createEditorProvider()
  const late: LatePage & LateActionPage = { api: null, actions: null }
  const actions = createEditorPageActions(provider, late, createEditorPageCards(provider, late, createPageText({})))
  expect(actions.editorOperations.clipDeletes).toBeDefined()
  expect(actions.momentsPanel.list).toBeNull()
  expect(() => actions.runResults.reset({ platform: 'twitch' })).toThrow('порты действий недоступны')

  const resetResultsView = vi.fn()
  late.actions = { resetResultsView } as unknown as LegacyActionPageApi
  actions.runResults.reset({ platform: 'twitch' })
  expect(resetResultsView).toHaveBeenCalledOnce()
  expect(resetResultsView).toHaveBeenCalledWith('twitch')
})
