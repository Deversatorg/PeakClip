/** Send one framing rerender request and resolve an accepted render if needed. */
export async function rerenderFraming<T = unknown>(
  payload: unknown,
  waitForRender: (renderId: string) => Promise<T>,
  fetchImpl: typeof fetch = fetch,
): Promise<T> {
  const response = await fetchImpl('/api/clips/rerender-framing', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  let data = await response.json() as { detail?: unknown; render_id?: string } & T

  if (!response.ok) {
    const error = new Error(data.detail ? String(data.detail) : `HTTP ${response.status}`) as Error & {
      status: number
      errorType: 'refusal' | 'error'
    }
    error.status = response.status
    error.errorType = response.status === 400 ? 'refusal' : 'error'
    throw error
  }

  if (response.status === 202 && data.render_id) {
    data = await waitForRender(data.render_id) as typeof data
  }

  return data
}
