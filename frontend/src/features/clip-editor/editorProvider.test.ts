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
  first.stageManage.setVisibility(true, false)
  expect(second.stageManage.getSnapshot().removeVisible).toBe(false)
  const close = vi.fn()
  const stop = first.bindStage({ open: vi.fn(), close, step: vi.fn(), release: vi.fn() })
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
  const module: EditorModule = { startEditorPage: vi.fn(() => ({ openRunForEditing, dispose })) }

  first.mount(module)
  expect(module.startEditorPage).toHaveBeenCalledWith(first)
  expect(first.ready).toBe(true)
  expect(second.ready).toBe(false)
  expect(() => first.mount(module)).toThrow('Editor is already mounted on this page')
  await first.open('run-a', 'c1', 'burn')
  expect(openRunForEditing).toHaveBeenCalledExactlyOnceWith('run-a', 'c1', 'burn')

  first.dispose()
  first.dispose()
  expect(dispose).toHaveBeenCalledOnce()
  expect(first.ready).toBe(false)
  expect(first.stageManage.getSnapshot().removeVisible).toBe(false)
  await first.open('run-b', 'c2', 'edit')
  expect(openRunForEditing).toHaveBeenCalledOnce()
})

it('keeps run clips and job context on their own page through a dialog close', () => {
  const first = createEditorProvider()
  const second = createEditorProvider()
  const clips = [{ uid: 'a', title: 'First' }, { uid: 'b', title: 'Second' }]

  first.runSnapshot.setJob('job-a')
  first.runSnapshot.setClips(clips, true)
  first.commands.close()
  expect(first.runSnapshot.getSnapshot()).toEqual({ jobId: 'job-a', clips, partial: true })
  expect(second.runSnapshot.getSnapshot()).toEqual({ jobId: null, clips: [], partial: false })

  first.runSnapshot.dropClip('a')
  expect(first.runSnapshot.getSnapshot().clips).toEqual([clips[1]])
  first.dispose()
  expect(first.runSnapshot.getSnapshot()).toEqual({ jobId: null, clips: [], partial: false })
})

it('forwards tile opening and set management to the page that bound them', () => {
  const provider = createEditorProvider()
  // Before the editor binds, buttons do nothing instead of throwing.
  provider.commands.open('a')
  provider.manage.remove('u1', true)
  const open = vi.fn()
  const stopStage = provider.bindStage({ open, close: vi.fn(), step: vi.fn(), release: vi.fn() })
  const manage = {
    remove: vi.fn(), replace: vi.fn(), removeOpen: vi.fn(), replaceOpen: vi.fn(), add: vi.fn(), toggleMoments: vi.fn(),
  }
  const stopManage = provider.bindManage(manage)
  const button = { disabled: false }
  provider.commands.open('a')
  provider.manage.remove('u1', true)
  provider.manage.replace('u2')
  provider.manage.removeOpen()
  provider.manage.replaceOpen()
  provider.manage.add(button)
  provider.manage.toggleMoments()
  stopManage()
  stopStage()
  provider.manage.remove('u3', false)
  provider.commands.open('b')
  expect(open.mock.calls).toEqual([['a']])
  expect(manage.remove.mock.calls).toEqual([['u1', true]])
  expect(manage.replace.mock.calls).toEqual([['u2']])
  expect(manage.removeOpen).toHaveBeenCalledOnce()
  expect(manage.replaceOpen).toHaveBeenCalledOnce()
  expect(manage.add.mock.calls).toEqual([[button]])
  expect(manage.toggleMoments).toHaveBeenCalledOnce()
})

it('a stale manage binding does not unbind its successor', () => {
  const provider = createEditorProvider()
  const first = { remove: vi.fn(), replace: vi.fn(), removeOpen: vi.fn(), replaceOpen: vi.fn(), add: vi.fn(), toggleMoments: vi.fn() }
  const second = { ...first, toggleMoments: vi.fn() }
  const stopFirst = provider.bindManage(first)
  provider.bindManage(second)
  stopFirst()
  provider.manage.toggleMoments()
  expect(second.toggleMoments).toHaveBeenCalledOnce()
  expect(first.toggleMoments).not.toHaveBeenCalled()
})
