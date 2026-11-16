import { createContext, useContext } from 'react'
import { EditorSession } from './editorSessionState'

export { EditorSession, type ClipKey, type EditorSessionSnapshot } from './editorSessionState'

export const EditorSessionContext = createContext<EditorSession | null>(null)

export function useEditorSession(): EditorSession {
  const session = useContext(EditorSessionContext)
  if (!session) throw new Error('Clip card is outside its editor session')
  return session
}
