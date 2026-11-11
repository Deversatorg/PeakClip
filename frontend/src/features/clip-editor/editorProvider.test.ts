// @vitest-environment node
import { expect, it, vi } from 'vitest'
import { createEditorProvider } from './editorProvider'
import type { EditorModule } from './editorRuntime'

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

it('owns one lazy editor runtime per page and releases it on page disposal', async () => {
  const first = createEditorProvider()
  const second = createEditorProvider()
  const openRunForEditing = vi.fn(async () => {})
  const dispose = vi.fn()
  const module: EditorModule = { initLegacy: vi.fn(() => ({ openRunForEditing, dispose })) }

  first.mount(module)
  expect(module.initLegacy).toHaveBeenCalledWith(first)
  expect(first.ready).toBe(true)
  expect(second.ready).toBe(false)
  expect(() => first.mount(module)).toThrow('Editor is already mounted on this page')
  await first.open('run-a', 'c1', 'burn')
  expect(openRunForEditing).toHaveBeenCalledExactlyOnceWith('run-a', 'c1', 'burn')

  first.dispose()
  first.dispose()
  expect(dispose).toHaveBeenCalledOnce()
  expect(first.ready).toBe(false)
  await first.open('run-b', 'c2', 'edit')
  expect(openRunForEditing).toHaveBeenCalledOnce()
})
