import { act, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { EditorSession } from '../features/clip-editor/editorSession'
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
