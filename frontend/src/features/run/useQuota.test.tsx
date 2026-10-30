import { act, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useQuota } from './useQuota'

function QuotaView({ url }: { url: string }) {
  const quota = useQuota({ platform: 'twitch', mode: 'highlights', url })
  return <output>{quota.duration ?? 'pending'}|{quota.hint?.text ?? 'no hint'}|{quota.limits.maxClips}</output>
}

const quotaBody = {
  unlimited: false,
  plan: { id: 'starter', title: 'Starter', monthlyMinutes: 120, maxVodMinutes: 240, maxClips: 10, maxHeight: 720, retentionDays: 7 },
  remainingMinutes: 60,
  usedMinutes: 60,
  reservedMinutes: 0,
  resetsAt: '2026-11-01T00:00:00Z',
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('useQuota', () => {
  it.each([{}, { unlimited: false }, { unlimited: false, plan: {} }])('an incomplete quota reply %j leaves the form without plan limits', async body => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), { status: 200 })))
    render(<QuotaView url="" />)
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    expect(screen.getByRole('status')).toHaveTextContent(/\|20$/)
  })

  it('loads quota and debounces a valid source duration lookup', async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/account/quota') return new Response(JSON.stringify(quotaBody), { status: 200 })
      return new Response(JSON.stringify({ duration: 300 }), { status: 200 })
    })
    vi.stubGlobal('fetch', fetchMock)
    const view = render(<QuotaView url="https://www.twitch.tv/videos/123" />)

    await act(async () => { await Promise.resolve() })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await act(async () => { await vi.advanceTimersByTimeAsync(700) })
    expect(screen.getByRole('status')).toHaveTextContent('300|')
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(String(fetchMock.mock.calls[1]?.[0])).toContain('/api/twitch/info?url=')
    view.unmount()
  })

  it('does not keep its window listeners after unmount', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(quotaBody), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    const remove = vi.spyOn(window, 'removeEventListener')
    const view = render(<QuotaView url="" />)
    view.unmount()
    expect(remove).toHaveBeenCalledWith('peakclip:account', expect.any(Function))
    expect(remove).toHaveBeenCalledWith('peakclip:devmode', expect.any(Function))
  })

  it('ignores an old quota response after the account changes', async () => {
    const replies: Array<(response: Response) => void> = []
    vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(resolve => { replies.push(resolve) })))
    const view = render(<QuotaView url="" />)
    expect(replies).toHaveLength(1)
    window.dispatchEvent(new CustomEvent('peakclip:account', { detail: { account: { email: 'new@example.com' } } }))
    expect(replies).toHaveLength(2)
    await act(async () => {
      replies[1]!(new Response(JSON.stringify({ ...quotaBody, plan: { ...quotaBody.plan, maxClips: 5 } }), { status: 200 }))
    })
    expect(screen.getByRole('status')).toHaveTextContent('|5')
    await act(async () => { replies[0]!(new Response(JSON.stringify(quotaBody), { status: 200 })) })
    expect(screen.getByRole('status')).toHaveTextContent('|5')
    view.unmount()
  })
})
