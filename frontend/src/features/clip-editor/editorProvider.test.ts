// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { createEditorProvider } from './editorProvider'

it('owns the selected clip and stage commands for one page', () => {
  const first = createEditorProvider()
  const second = createEditorProvider()
  first.session.replaceClips(['a', 'b'])
  first.session.open('b')
  expect(second.session.getSnapshot().selectedKey).toBeNull()
  const close = vi.fn()
  const stop = first.bindStage({ close, step: vi.fn(), release: vi.fn() })
  first.commands.close()
  stop()
  first.commands.close()
  expect(close).toHaveBeenCalledOnce()
  expect(second.commands).not.toBe(first.commands)
})
