import { submitRenderRequest } from './renderRequest'

/** Submit a framing render and resolve a queued render before returning it. */
export async function rerenderFraming<T = unknown>(
  payload: unknown,
  waitForRender: (renderId: string) => Promise<T>,
  fetchImpl: typeof fetch = fetch,
  actor?: string | null,
): Promise<T> {
  return submitRenderRequest<T>('framing', '/api/clips/rerender-framing', payload, {
    fetchImpl,
    ...(actor === undefined ? {} : { actor }),
    waitForRender: (id) => waitForRender(id),
  })
}
