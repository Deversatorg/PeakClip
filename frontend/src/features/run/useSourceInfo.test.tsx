import { act, render, screen, fireEvent } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useSourceInfo } from './useSourceInfo'

function View({ url }: { url: string }) {
  const source = useSourceInfo(url)
  return <div><output>{source.loading ? 'loading' : source.data?.title ?? source.error?.kind ?? 'empty'}</output><button onClick={source.retry}>retry</button></div>
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('useSourceInfo', () => {
  it('requests once per trimmed URL and aborts the request when the URL changes', async () => {
    const signals: AbortSignal[] = []
    vi.stubGlobal('fetch', vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.signal) signals.push(init.signal)
      return Promise.resolve(new Response(JSON.stringify({ duration: 30, title: 'clip' }), { status: 200 }))
    }))
    const view = render(<View url=" https://youtu.be/abc " />)
    await act(async () => { await Promise.resolve() })
    expect(fetch).toHaveBeenCalledTimes(1)
    view.rerender(<View url="https://youtu.be/abc" />)
    expect(fetch).toHaveBeenCalledTimes(1)
    view.rerender(<View url="https://youtu.be/def" />)
    expect(signals[0]?.aborted).toBe(true)
    expect(fetch).toHaveBeenCalledTimes(2)
  })

  it('waits for a 429 deadline and does not loop before it', async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response('', { status: 429, headers: { 'Retry-After': '3' } }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ duration: 30, title: 'recovered' }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    render(<View url="https://youtu.be/abc" />)
    await act(async () => { await Promise.resolve() })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await act(async () => { await vi.advanceTimersByTimeAsync(2999) })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await act(async () => { await vi.advanceTimersByTimeAsync(1) })
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('status')).toHaveTextContent('recovered')
  })

  it('lets an explicit retry run immediately and drops an old account response', async () => {
    const resolvers: Array<(response: Response) => void> = []
    const fetchMock = vi.fn(() => new Promise<Response>(resolve => { resolvers.push(resolve) }))
    vi.stubGlobal('fetch', fetchMock)
    render(<View url="https://youtu.be/abc" />)
    await act(async () => { window.dispatchEvent(new CustomEvent('peakclip:account', { detail: { account: { email: 'new@example.com' } } })) })
    expect(fetchMock).toHaveBeenCalledTimes(2)
    await act(async () => { resolvers[1]!(new Response(JSON.stringify({ duration: 30, title: 'new' }), { status: 200 })) })
    await act(async () => { resolvers[0]!(new Response(JSON.stringify({ duration: 30, title: 'old' }), { status: 200 })) })
    expect(screen.getByRole('status')).toHaveTextContent('new')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'retry' })) })
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })
})
