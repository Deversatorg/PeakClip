// @vitest-environment node
import { describe, expect, it, vi } from 'vitest'
import { registerResultsPort, resultsPort, type ResultsPort } from './resultsPort'

describe('legacy results port', () => {
  it('replays calls made during React recovery before legacy islands register', () => {
    const data = { status: 'running', clips: [] }
    resultsPort.reset({ platform: 'twitch' })
    resultsPort.snapshot('job-early', data)
    const port: ResultsPort = {
      reset: vi.fn(), snapshot: vi.fn(), settle: vi.fn(),
    }

    const unregister = registerResultsPort(port)

    expect(port.reset).toHaveBeenCalledWith({ platform: 'twitch' })
    expect(port.snapshot).toHaveBeenCalledWith('job-early', data)
    unregister()
  })

  it('forwards reset, snapshot and settle to the current legacy owner', () => {
    const port: ResultsPort = {
      reset: vi.fn(), snapshot: vi.fn(), settle: vi.fn(),
    }
    const unregister = registerResultsPort(port)
    const data = { status: 'running', clips: [] }

    resultsPort.reset({ platform: 'youtube', vertical: 'auto' })
    resultsPort.snapshot('job-1', data)
    resultsPort.settle('job-1', data)

    expect(port.reset).toHaveBeenCalledWith({ platform: 'youtube', vertical: 'auto' })
    expect(port.snapshot).toHaveBeenCalledWith('job-1', data)
    expect(port.settle).toHaveBeenCalledWith('job-1', data)
    unregister()
  })

  it('does not let stale cleanup unregister a replacement owner', () => {
    const first: ResultsPort = { reset: vi.fn(), snapshot: vi.fn(), settle: vi.fn() }
    const second: ResultsPort = { reset: vi.fn(), snapshot: vi.fn(), settle: vi.fn() }
    const unregisterFirst = registerResultsPort(first)
    registerResultsPort(second)
    unregisterFirst()

    resultsPort.reset()
    expect(second.reset).toHaveBeenCalledOnce()
  })
})
