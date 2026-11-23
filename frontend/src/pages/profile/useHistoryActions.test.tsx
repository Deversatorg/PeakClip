import { act, renderHook } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { UNDO_MS, useHistoryActions } from './useHistoryActions'

it('acknowledges a live deletion with HTTP 202 and refreshes the history', async () => {
  vi.useFakeTimers()
  const fetch = vi.fn().mockResolvedValue({ status: 202 })
  vi.stubGlobal('fetch', fetch)
  const run = { runId: 'stream-1', kind: 'stream', clips: [] }
  const changed = vi.fn()
  const runs = [run]
  try {
    const { result } = renderHook(() => useHistoryActions({ runs,
      t: (_key: string, fallback: string) => fallback, onChanged: changed }))
    act(() => result.current.deleteRun(run, 'Live', vi.fn()))
    expect(fetch).not.toHaveBeenCalled()
    await act(async () => { await vi.advanceTimersByTimeAsync(UNDO_MS) })
    expect(fetch).toHaveBeenCalledWith('/api/runs/stream-1', { method: 'DELETE', keepalive: false })
    expect(result.current.toasts).toEqual([expect.objectContaining({ text: 'Завершаем и удаляем' })])
    expect(changed).toHaveBeenCalledOnce()
  } finally {
    vi.unstubAllGlobals()
    vi.useRealTimers()
  }
})
