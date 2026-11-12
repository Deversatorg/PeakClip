import { afterEach, expect, it, vi } from 'vitest'
import { createEditorHost } from './editorHost'
import type { EditorModule, EditorRuntime } from './editorRuntime'

afterEach(() => vi.restoreAllMocks())

function legacy() {
  const editor = { openRunForEditing: vi.fn(async () => {}), dispose: vi.fn() } satisfies EditorRuntime
  const module = { startEditorPage: vi.fn(() => editor) } satisfies EditorModule
  let release!: (value: EditorModule) => void
  const pending = new Promise<EditorModule>(resolve => { release = resolve })
  const load = vi.fn(() => pending)
  return { editor, module, load, release: () => release(module) }
}

it('one editor per page: start and open share one startEditorPage', async () => {
  const l = legacy()
  const host = createEditorHost(l.load)
  const started = host.start()
  const opened = host.open('run-a', 'c1', 'edit')
  l.release()
  expect(await started).toBe(true)
  await opened
  expect(l.load).toHaveBeenCalledOnce()
  expect(l.module.startEditorPage).toHaveBeenCalledOnce()
  expect(l.module.startEditorPage).toHaveBeenCalledWith(expect.objectContaining({
    resultChannel: expect.objectContaining({ bind: expect.any(Function) }),
    session: expect.objectContaining({ open: expect.any(Function) }),
  }))
  expect(l.editor.openRunForEditing).toHaveBeenCalledWith('run-a', 'c1', 'edit')
})

it('while the module loads, the last click wins', async () => {
  const l = legacy()
  const host = createEditorHost(l.load)
  const first = host.open('run-a', 'c1')
  const second = host.open('run-b', 'c2', 'burn')
  l.release()
  await Promise.all([first, second])
  expect(l.editor.openRunForEditing).toHaveBeenCalledOnce()
  expect(l.editor.openRunForEditing).toHaveBeenCalledWith('run-b', 'c2', 'burn')
})

it('leaving the page before the module arrives starts nothing', async () => {
  const l = legacy()
  const host = createEditorHost(l.load)
  const opened = host.open('run-a', 'c1', 'burn')
  host.dispose()
  l.release()
  await opened
  expect(l.module.startEditorPage).not.toHaveBeenCalled()
  expect(await host.start()).toBe(false)
})

it('leaving the page hands the pending open back to the editor to drop', async () => {
  const l = legacy()
  const host = createEditorHost(l.load)
  l.release()
  await host.open('run-a', 'c1')
  host.dispose()
  expect(l.editor.dispose).toHaveBeenCalledOnce()
  await host.open('run-b', 'c2')
  expect(l.editor.openRunForEditing).toHaveBeenCalledOnce()
})

it('a failed load is retried by the next action', async () => {
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  const l = legacy()
  const load = vi.fn<() => Promise<EditorModule>>()
    .mockRejectedValueOnce(new Error('chunk'))
    .mockResolvedValue(l.module)
  const host = createEditorHost(load)
  expect(await host.start()).toBe(false)
  await host.open('run-a', 'c1')
  expect(load).toHaveBeenCalledTimes(2)
  expect(l.editor.openRunForEditing).toHaveBeenCalledWith('run-a', 'c1', null)
})
