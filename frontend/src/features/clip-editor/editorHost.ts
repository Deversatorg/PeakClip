import { useEffect, useMemo, useRef, useState } from 'react'
import { createEditorProvider, type EditorProvider } from './editorProvider'

/* Один вход в редактор клипа для главной и истории (этап 5, порция 5.2).
   Пока окно рисует legacy.js, хост — тонкая обёртка над initLegacy, и
   страницы не импортируют legacy.js сами. Последний клик побеждает; после
   dispose (уход со страницы) ни загрузка модуля, ни летящий ответ не
   открывают окно и ничего не отправляют от имени ушедшей страницы (M03). */

export type EditorIntent = 'edit' | 'burn' | null

export interface LegacyEditor {
  openRunForEditing(jobId: string, candidateId: string | null, intent?: EditorIntent): Promise<void> | void
  dispose?(): void
}
export interface LegacyModule { initLegacy(provider?: EditorProvider): LegacyEditor }

export interface EditorHost {
  /** Поднять редактор страницы. false — страница уже ушла или модуль не загрузился. */
  start(): Promise<boolean>
  open(jobId: string, candidateId: string | null, intent?: EditorIntent): Promise<void>
  dispose(): void
  readonly results: EditorProvider['results']
  readonly session: EditorProvider['session']
  readonly commands: EditorProvider['commands']
}

const loadLegacy = () => import('../../legacy') as Promise<LegacyModule>

export function createEditorHost(
  load: () => Promise<LegacyModule> = loadLegacy,
  provider: EditorProvider = createEditorProvider(),
): EditorHost {
  // Owned by the React page host, not by the dialog or the legacy module.
  let editor: LegacyEditor | null = null
  let starting: Promise<LegacyEditor | null> | null = null
  let disposed = false
  let ticket = 0

  function start(): Promise<LegacyEditor | null> {
    if (disposed) return Promise.resolve(null)
    if (!starting) {
      starting = load().then(module => {
        if (disposed) return null
        editor = module.initLegacy(provider)
        return editor
      }, error => {
        // Следующая попытка грузит модуль заново.
        starting = null
        console.warn('Legacy init:', error)
        return null
      })
    }
    return starting
  }

  return {
    results: provider.results,
    session: provider.session,
    commands: provider.commands,
    start: async () => (await start()) !== null,
    async open(jobId, candidateId, intent = null) {
      const mine = ++ticket
      // Редактор уже поднят — открыть сразу, в том же такте, что клик.
      if (editor && !disposed) return void await editor.openRunForEditing(jobId, candidateId, intent)
      const current = await start()
      if (!current || disposed || mine !== ticket) return
      await current.openRunForEditing(jobId, candidateId, intent)
    },
    dispose() {
      disposed = true
      ticket += 1
      editor?.dispose?.()
      editor = null
    },
  }
}

/** Хост на время жизни страницы: снятие страницы — dispose. */
export function useEditorHost(): Pick<EditorHost, 'start' | 'open' | 'results' | 'session' | 'commands'> {
  const host = useRef<EditorHost | null>(null)
  const [provider] = useState(createEditorProvider)
  useEffect(() => {
    const own = createEditorHost(undefined, provider)
    host.current = own
    return () => {
      own.dispose()
      if (host.current === own) host.current = null
    }
  }, [provider])
  return useMemo(() => ({
    results: provider.results,
    session: provider.session,
    commands: provider.commands,
    start: () => host.current?.start() ?? Promise.resolve(false),
    open: (jobId, candidateId, intent) => host.current?.open(jobId, candidateId, intent) ?? Promise.resolve(),
  }), [provider])
}
