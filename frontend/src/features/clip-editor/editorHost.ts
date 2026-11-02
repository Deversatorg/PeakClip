import { useEffect, useMemo, useRef } from 'react'

/* Один вход в редактор клипа для главной и истории (этап 5, порция 5.2).
   Пока окно рисует legacy.js, хост — тонкая обёртка над initLegacy, и
   страницы не импортируют legacy.js сами. Последний клик побеждает; после
   dispose (уход со страницы) ни загрузка модуля, ни летящий ответ не
   открывают окно и ничего не отправляют от имени ушедшей страницы (M03). */

export type EditorIntent = 'edit' | 'burn' | null
export type RunFormOption = { runForm?: 'react' | 'legacy' }

export interface LegacyEditor {
  openRunForEditing(jobId: string, candidateId: string | null, intent?: EditorIntent): Promise<void> | void
  dispose?(): void
}
export interface LegacyModule { initLegacy(options?: RunFormOption): LegacyEditor }

export interface EditorHost {
  /** Поднять редактор страницы. false — страница уже ушла или модуль не загрузился. */
  start(options?: RunFormOption): Promise<boolean>
  open(jobId: string, candidateId: string | null, intent?: EditorIntent): Promise<void>
  dispose(): void
}

const loadLegacy = () => import('../../legacy') as Promise<LegacyModule>

export function createEditorHost(load: () => Promise<LegacyModule> = loadLegacy): EditorHost {
  let editor: LegacyEditor | null = null
  let starting: Promise<LegacyEditor | null> | null = null
  let disposed = false
  let ticket = 0

  function start(options?: RunFormOption): Promise<LegacyEditor | null> {
    if (disposed) return Promise.resolve(null)
    if (!starting) {
      starting = load().then(module => {
        if (disposed) return null
        editor = module.initLegacy(options)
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
    start: async options => (await start(options)) !== null,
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
export function useEditorHost(): Pick<EditorHost, 'start' | 'open'> {
  const host = useRef<EditorHost | null>(null)
  useEffect(() => {
    const own = createEditorHost()
    host.current = own
    return () => {
      own.dispose()
      if (host.current === own) host.current = null
    }
  }, [])
  return useMemo(() => ({
    start: options => host.current?.start(options) ?? Promise.resolve(false),
    open: (jobId, candidateId, intent) => host.current?.open(jobId, candidateId, intent) ?? Promise.resolve(),
  }), [])
}
