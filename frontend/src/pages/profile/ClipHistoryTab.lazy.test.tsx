import { act, fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const legacy = vi.hoisted(() => {
  type Module = { startEditorPage: () => { openRunForEditing: (...args: unknown[]) => void } }
  let resolveImport!: (module: Module) => void
  let importPromise: Promise<Module>
  const resetImport = () => {
    importPromise = new Promise<Module>((resolve) => { resolveImport = resolve })
  }
  resetImport()
  const openRunForEditing = vi.fn()
  const startEditorPage = vi.fn(() => ({ openRunForEditing }))
  return { getImportPromise: () => importPromise, resetImport, resolveImport: (module: Module) => resolveImport(module), openRunForEditing, startEditorPage }
})

vi.mock('../../features/clip-editor/editorPage', () => legacy.getImportPromise())
vi.mock('../../components/ClipStage', () => ({ default: () => <div id="clipStage" /> }))
vi.mock('./HistoryRun', () => ({
  default: ({ run, onEdit }: { run: { runId: string; clips: { candidateId: string }[] }; onEdit: (run: { runId: string }, clip: { candidateId: string }, intent: string) => void }) => (
    <div>
      <button type="button" onClick={() => onEdit(run, run.clips[0]!, 'edit')}>Edit {run.runId}</button>
    </div>
  ),
}))
vi.mock('./HistoryToasts', () => ({ default: () => null }))
vi.mock('./HistoryEmpty', () => ({ default: () => null }))
vi.mock('./ClearHistoryDialog', () => ({ default: () => null }))

let ClipHistoryTab: typeof import('./ClipHistoryTab').default

const runs = [
  { runId: 'run-a', reranker: 'heuristic', startedAt: '2026-01-01T00:00:00Z', clips: [{ key: 'clip-a', candidateId: 'clip-a' }] },
  { runId: 'run-b', reranker: 'heuristic', startedAt: '2026-01-02T00:00:00Z', clips: [{ key: 'clip-b', candidateId: 'clip-b' }] },
] as never[]

function renderTab() {
  return render(<ClipHistoryTab runs={runs} total={2} storage={null} t={(_key: string, fallback: string) => fallback}
    onChanged={undefined} onEdited={undefined} onStopRun={undefined} />)
}

async function resolveLegacyImport() {
  await act(async () => {
    legacy.resolveImport({ startEditorPage: legacy.startEditorPage })
    await legacy.getImportPromise()
  })
}

describe('ClipHistoryTab lazy legacy editor', () => {
  beforeEach(async () => {
    vi.resetModules()
    legacy.resetImport()
    ClipHistoryTab = (await import('./ClipHistoryTab')).default
    legacy.startEditorPage.mockClear()
    legacy.openRunForEditing.mockClear()
  })

  it('initializes one legacy editor on the first edit and reuses it', async () => {
    renderTab()
    expect(legacy.startEditorPage).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Edit run-a' }))
    await resolveLegacyImport()
    expect(legacy.startEditorPage).toHaveBeenCalledTimes(1)
    expect(legacy.openRunForEditing).toHaveBeenCalledWith('run-a', 'clip-a', 'edit')

    fireEvent.click(screen.getByRole('button', { name: 'Edit run-b' }))
    expect(legacy.startEditorPage).toHaveBeenCalledTimes(1)
    expect(legacy.openRunForEditing).toHaveBeenLastCalledWith('run-b', 'clip-b', 'edit')
  })

  it('opens only the latest edit when clicks happen while import is pending', async () => {
    renderTab()

    fireEvent.click(screen.getByRole('button', { name: 'Edit run-a' }))
    fireEvent.click(screen.getByRole('button', { name: 'Edit run-b' }))
    await resolveLegacyImport()

    expect(legacy.startEditorPage).toHaveBeenCalledTimes(1)
    expect(legacy.openRunForEditing).toHaveBeenCalledTimes(1)
    expect(legacy.openRunForEditing).toHaveBeenCalledWith('run-b', 'clip-b', 'edit')
  })

  it('does not open an edit if the tab unmounts before import resolves', async () => {
    const { unmount } = renderTab()
    fireEvent.click(screen.getByRole('button', { name: 'Edit run-a' }))
    unmount()
    await resolveLegacyImport()

    expect(legacy.startEditorPage).not.toHaveBeenCalled()
    expect(legacy.openRunForEditing).not.toHaveBeenCalled()
  })
})
