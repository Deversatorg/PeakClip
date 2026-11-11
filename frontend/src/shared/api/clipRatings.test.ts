// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest'
import { ratingPath, ratingPayload, saveRating } from './clipRatings'

afterEach(() => { vi.unstubAllGlobals() })

const reply = (status: number, body: unknown) =>
  new Response(typeof body === 'string' ? body : JSON.stringify(body), { status })

it('a grade is a relevance, invalid is a broken-file tag', () => {
  expect(ratingPayload('0')).toEqual({ relevance: 0, review_status: 'graded', issue_tags: [], note: '' })
  expect(ratingPayload('3')).toEqual({ relevance: 3, review_status: 'graded', issue_tags: [], note: '' })
  expect(ratingPayload('invalid')).toEqual(
    { relevance: null, review_status: 'invalid', issue_tags: ['technical_error'], note: '' })
})

it('the path encodes run, candidate and version', () => {
  expect(ratingPath('r 1', 'c/2', 'v?3')).toBe('/api/runs/r%201/candidates/c%2F2/versions/v%3F3/ratings')
})

it('posts the grade and reads the outcome', async () => {
  const fetch = vi.fn().mockResolvedValue(reply(200, { rating: {} }))
  vi.stubGlobal('fetch', fetch)
  expect(await saveRating('r1', 'c1', 'v1', '2')).toEqual({ kind: 'saved' })
  expect(fetch).toHaveBeenCalledWith('/api/runs/r1/candidates/c1/versions/v1/ratings', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ relevance: 2, review_status: 'graded', issue_tags: [], note: '' }),
  })
})

it('a refusal gives the server reason, or the status when there is none', async () => {
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(reply(409, { detail: 'Версия устарела' }))
    .mockResolvedValueOnce(reply(500, {})))
  expect(await saveRating('r1', 'c1', 'v1', '2')).toEqual({ kind: 'failed', reason: 'Версия устарела' })
  expect(await saveRating('r1', 'c1', 'v1', '2')).toEqual({ kind: 'failed', reason: 'HTTP 500' })
})

it('a lost connection or an unreadable answer is not a saved grade', async () => {
  vi.stubGlobal('fetch', vi.fn()
    .mockRejectedValueOnce(new TypeError('Failed to fetch'))
    .mockResolvedValueOnce(reply(200, '<html>')))
  expect(await saveRating('r1', 'c1', 'v1', '2')).toEqual({ kind: 'failed', reason: 'Failed to fetch' })
  expect(await saveRating('r1', 'c1', 'v1', '2')).toMatchObject({ kind: 'failed' })
})
