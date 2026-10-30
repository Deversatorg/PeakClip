import { StrictMode } from 'react'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { useAuthEnabled, useLab } from '../../useLab'
import { HealthProvider } from './HealthProvider'
import { HealthStore, type RawHealth } from './healthStore'

function Flags() {
  const lab = useLab()
  const auth = useAuthEnabled()
  return <output>{String(lab)}:{String(auth)}</output>
}

describe('HealthProvider', () => {
  it('shares one health request in StrictMode and updates flags after retry', async () => {
    const request = vi.fn<() => Promise<RawHealth>>()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValue({ ok: true, status: 200, data: { ok: true, lab: true, auth: true, pilotPaused: false } })
    const store = new HealthStore(request, document)
    const view = render(<StrictMode><HealthProvider store={store}><Flags /></HealthProvider></StrictMode>)
    await screen.findByText('false:false')
    expect(request).toHaveBeenCalledTimes(1)
    document.dispatchEvent(new Event('visibilitychange'))
    await screen.findByText('true:true')
    expect(request).toHaveBeenCalledTimes(2)
    view.unmount()
  })
})
