import { useEffect, useMemo, useRef, useState } from 'react'
import { createEditorProvider, type EditorProvider } from './editorProvider'
import type { EditorIntent, EditorModule, EditorRuntime } from './editorRuntime'

/* Один вход в редактор клипа для главной и истории (этап 5, порция 5.2).
   Провайдер владеет редактором страницы; хост только загружает его лениво.
   Страницы не импортируют вход редактора (editorPage) сами. Последний клик побеждает; после
   dispose (уход со страницы) ни загрузка модуля, ни летящий ответ не
   открывают окно и ничего не отправляют от имени ушедшей страницы (M03). */

export type { EditorIntent } from './editorRuntime'
export type LegacyEditor = EditorRuntime
export type LegacyModule = EditorModule

export interface EditorHost {
  /** Поднять редактор страницы. false — страница уже ушла или модуль не загрузился. */
  start(): Promise<boolean>
  open(jobId: string, candidateId: string | null, intent?: EditorIntent): Promise<void>
  dispose(): void
  readonly results: EditorProvider['results']
  readonly session: EditorProvider['session']
  readonly stageManage: EditorProvider['stageManage']
  readonly commands: EditorProvider['commands']
  readonly manage: EditorProvider['manage']
}

const loadLegacy = () => import('./editorPage') as Promise<EditorModule>

export function createEditorHost(
  load: () => Promise<EditorModule> = loadLegacy,
  provider: EditorProvider = createEditorProvider(),
): EditorHost {
  // Owned by the React page host, not by the dialog or the legacy module.
  let starting: Promise<boolean> | null = null
  let disposed = false
  let ticket = 0

  function start(): Promise<boolean> {
    if (disposed) return Promise.resolve(false)
    if (!starting) {
      starting = load().then(module => {
        if (disposed) return false
        provider.mount(module)
        return true
      }, error => {
        // Следующая попытка грузит модуль заново.
        starting = null
        console.warn('Legacy init:', error)
        return false
      })
    }
    return starting
  }

  return {
    results: provider.results,
    session: provider.session,
    stageManage: provider.stageManage,
    commands: provider.commands,
    manage: provider.manage,
    start,
    async open(jobId, candidateId, intent = null) {
      const mine = ++ticket
      // Редактор уже поднят — открыть сразу, в том же такте, что клик.
      if (provider.ready && !disposed) return void await provider.open(jobId, candidateId, intent)
      const current = await start()
      if (!current || disposed || mine !== ticket) return
      await provider.open(jobId, candidateId, intent)
    },
    dispose() {
      disposed = true
      ticket += 1
      provider.dispose()
    },
  }
}

/** Хост на время жизни страницы: снятие страницы — dispose. */
export function useEditorHost(): Pick<EditorHost, 'start' | 'open' | 'results' | 'session' | 'stageManage' | 'commands' | 'manage'> {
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
    stageManage: provider.stageManage,
    commands: provider.commands,
    manage: provider.manage,
    start: () => host.current?.start() ?? Promise.resolve(false),
    open: (jobId, candidateId, intent) => host.current?.open(jobId, candidateId, intent) ?? Promise.resolve(),
  }), [provider])
}
