import { expect, it, vi } from 'vitest'
import { createEditorOperationProvider } from './editorOperationProvider'

it('binds one controller set to the page and rejects a second startEditorPage', () => {
  const provider = createEditorOperationProvider<{ finish: () => void }>()
  const finish = vi.fn()
  const create = vi.fn(() => ({ finish }))
  const operations = provider.provide(create)
  expect(() => provider.provide(create)).toThrow('already bound')
  operations.finish()
  expect(create).toHaveBeenCalledOnce()
  expect(finish).toHaveBeenCalledOnce()
})
