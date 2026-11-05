import { expect, it, vi } from 'vitest'
import { createEditorOperationProvider } from './editorOperationProvider'

it('keeps pending operations when the dialog closes and opens again', () => {
  const provider = createEditorOperationProvider<{ finish: () => void }>()
  const finish = vi.fn()
  const create = vi.fn(() => ({ finish }))
  const firstOpen = provider.provide(create)

  // Closing the dialog does not dispose the page's provider.
  const secondOpen = provider.provide(create)
  expect(secondOpen).toBe(firstOpen)
  secondOpen.finish()
  expect(create).toHaveBeenCalledOnce()
  expect(finish).toHaveBeenCalledOnce()
})
