import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { useCallback, useState } from 'react'
import { HealthProvider } from './HealthProvider'
import { HealthStore } from './healthStore'
import { DEFAULT_FORM, reduceForm, type RunFormState } from './formModel'
import MethodCard from './MethodCard'

const ready = (localMlAvailable: boolean) => new HealthStore(async () => ({
  ok: true, status: 200, data: { ok: true, pilotPaused: false, local_ml: { available: localMlAvailable } },
}), document)

function Controlled({ initial = DEFAULT_FORM }: { initial?: RunFormState }) {
  const [state, setState] = useState(initial)
  const onChange = useCallback((patch: Partial<RunFormState>) => setState(value => reduceForm(value, patch)), [])
  return <><MethodCard state={state} onChange={onChange} /><output data-testid="method">
    {state.method}:{state.mlDepth}:{state.candidateCount}
  </output></>
}

describe('MethodCard', () => {
  it('falls back to chat when health confirms the local model is unavailable', async () => {
    const store = ready(false)
    await store.refresh()
    render(<HealthProvider store={store}><Controlled /></HealthProvider>)
    await waitFor(() => expect(screen.getByTestId('method')).toHaveTextContent('off:standard:20'))
    expect(screen.getByRole('radio', { name: /Умный отбор/ })).toBeDisabled()
  })

  it('changes the depth and candidate pool as one controlled choice', async () => {
    const store = ready(true)
    await store.refresh()
    render(<HealthProvider store={store}><Controlled /></HealthProvider>)
    fireEvent.click(screen.getByRole('radio', { name: /Максимум/ }))
    expect(screen.getByTestId('method')).toHaveTextContent('local_ml_only:max:40')
    fireEvent.click(screen.getByRole('radio', { name: /По реакции чата/ }))
    expect(screen.getByTestId('method')).toHaveTextContent('off:max:20')
  })
})
