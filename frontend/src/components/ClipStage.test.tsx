import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { EditorSession } from '../features/clip-editor/editorSession'
import { createStageManageStore } from '../features/clip-editor/stageManageStore'
import ClipStage from './ClipStage'

it('renders the selected position and navigation from the editor session', () => {
  const session = new EditorSession()
  render(<ClipStage session={session} />)
  const previous = screen.getByRole('button', { name: 'Предыдущий клип (←)', hidden: true })
  const next = screen.getByRole('button', { name: 'Следующий клип (→)', hidden: true })
  expect(previous).toBeDisabled()
  expect(next).toBeDisabled()
  expect(document.querySelector('#clipStageCount')?.textContent).toBe('')

  act(() => { session.replaceClips(['first', 'second']); session.open('first') })
  expect(document.querySelector('#clipStageCount')).toHaveTextContent('1 из 2')
  expect(previous).toBeEnabled()
  expect(next).toBeEnabled()

  act(() => session.step(-1))
  expect(document.querySelector('#clipStageCount')).toHaveTextContent('2 из 2')
  act(() => session.replaceClips(['second']))
  expect(document.querySelector('#clipStageCount')).toHaveTextContent('1 из 1')
  expect(previous).toBeDisabled()

  act(() => session.close())
  expect(document.querySelector('#clipStageCount')?.textContent).toBe('')
})

function setupCommands() {
  const session = new EditorSession(['first', 'second'])
  session.open('first')
  const commands = {
    open: vi.fn(),
    close: vi.fn(),
    step: vi.fn(),
    release: vi.fn(),
  }
  const view = render(<ClipStage session={session} commands={commands} />)
  const dialog = document.querySelector<HTMLDialogElement>('#clipStage')!
  dialog.setAttribute('open', '')
  return { commands, dialog, session, view }
}

it('routes close and previous/next controls to stage commands', () => {
  const { commands } = setupCommands()

  fireEvent.click(screen.getByRole('button', { name: 'Закрыть (Esc)' }))
  fireEvent.click(screen.getByRole('button', { name: 'Предыдущий клип (←)' }))
  fireEvent.click(screen.getByRole('button', { name: 'Следующий клип (→)' }))

  expect(commands.close).toHaveBeenCalledOnce()
  expect(commands.step.mock.calls).toEqual([[-1], [1]])
})

it('closes only when a backdrop click lands outside the dialog bounds', () => {
  const { commands, dialog } = setupCommands()
  vi.spyOn(dialog, 'getBoundingClientRect').mockReturnValue({
    x: 100, y: 100, left: 100, top: 100, right: 500, bottom: 400,
    width: 400, height: 300, toJSON: () => ({}),
  })

  fireEvent.click(dialog, { clientX: 50, clientY: 150 })
  fireEvent.click(dialog, { clientX: 200, clientY: 150 })

  expect(commands.close).toHaveBeenCalledOnce()
})

it('routes arrow keys to stage navigation except from interactive controls', () => {
  const { commands, dialog } = setupCommands()
  const clips = dialog.querySelector('.clips')!
  const targets = [
    document.createElement('input'),
    document.createElement('video'),
    Object.assign(document.createElement('button'), { className: 'clip__tab' }),
    Object.assign(document.createElement('div'), { role: 'slider' }),
    document.createElement('div'),
  ]
  targets[4]!.setAttribute('contenteditable', 'true')
  targets.forEach(target => clips.append(target))

  fireEvent.keyDown(dialog, { key: 'ArrowLeft' })
  fireEvent.keyDown(dialog, { key: 'ArrowRight' })
  targets.forEach(target => fireEvent.keyDown(target, { key: 'ArrowRight' }))

  expect(commands.step.mock.calls).toEqual([[-1], [1]])
})

it('releases stage resources once when the native dialog closes', () => {
  const { commands, dialog, session, view } = setupCommands()
  view.rerender(<ClipStage session={session} commands={commands} />)
  dialog.removeAttribute('open')
  fireEvent(dialog, new Event('close'))

  expect(commands.release).toHaveBeenCalledOnce()
})

it('a close event that arrives after the window reopened releases nothing', () => {
  const { commands, dialog, session, view } = setupCommands()
  view.rerender(<ClipStage session={session} commands={commands} />)
  // close() then showModal() for another clip before the queued close event.
  dialog.setAttribute('open', '')
  fireEvent(dialog, new Event('close'))

  expect(commands.release).not.toHaveBeenCalled()
})

it('releases an open stage when its route unmounts', () => {
  const { commands, view } = setupCommands()
  view.unmount()
  expect(commands.release).toHaveBeenCalledOnce()
})

it('releases after close was requested even if the route unmounts before the close event', () => {
  const { commands, dialog, view } = setupCommands()
  dialog.removeAttribute('open')
  view.unmount()
  expect(commands.release).toHaveBeenCalledOnce()
})

it('the window delete and replace buttons act on the open clip through the page', () => {
  const session = new EditorSession(['first'])
  session.open('first')
  const manage = { removeOpen: vi.fn(), replaceOpen: vi.fn() }
  const controls = createStageManageStore()
  render(<ClipStage session={session} manage={manage} controls={controls} />)
  const remove = document.querySelector<HTMLButtonElement>('#clipStageDelete')!
  const replace = document.querySelector<HTMLButtonElement>('#clipStageReplace')!
  expect(remove.hidden).toBe(true)
  expect(replace.hidden).toBe(true)
  act(() => controls.setVisibility(true, true))
  expect(remove.hidden).toBe(false)
  expect(replace.hidden).toBe(false)
  remove.click()
  replace.click()
  expect(manage.removeOpen).toHaveBeenCalledOnce()
  expect(manage.replaceOpen).toHaveBeenCalledOnce()
  act(() => controls.setBusy(true))
  expect(remove).toBeDisabled()
  expect(replace).toBeDisabled()
  act(() => controls.setBusy(false))
  expect(remove).toBeEnabled()
  expect(replace).toBeEnabled()
  act(() => controls.setVisibility(false, false))
  expect(remove.hidden).toBe(true)
  expect(replace.hidden).toBe(true)
})
