// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest'
import { clearRenderAttempt, renderAttemptStorageKey, takeRenderAttempt } from './renderAttempt'

const URL = '/api/clips/rerender-title'
const BODY = '{"clipId":"clip-1","title":"A"}'

function memoryStorage() {
  const data = new Map<string, string>()
  return {
    data,
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => void data.set(key, value),
    removeItem: (key: string) => void data.delete(key),
  }
}

afterEach(() => vi.unstubAllGlobals())

it('namespaces by encoded operation and actor', () => {
  expect(renderAttemptStorageKey('frame/edit', 'user-1')).toBe('peakclip:render-attempt:frame%2Fedit:user-1')
  expect(renderAttemptStorageKey('title', null)).toBe('peakclip:render-attempt:title:anon')
})

it('reuses an exact request and keeps distinct clip bodies concurrently', () => {
  const storage = memoryStorage()
  vi.stubGlobal('sessionStorage', storage)
  const first = takeRenderAttempt('title', 'user-1', URL, BODY)
  expect(takeRenderAttempt('title', 'user-1', URL, BODY)).toEqual(first)
  const second = takeRenderAttempt('title', 'user-1', URL, '{"clipId":"clip-2"}')
  expect(second.key).not.toBe(first.key)
  expect(JSON.parse(storage.data.get(first.storageKey) ?? '[]')).toHaveLength(2)
})

it('isolates operation, actor, URL, and body', () => {
  vi.stubGlobal('sessionStorage', memoryStorage())
  const first = takeRenderAttempt('title', 'user-1', URL, BODY)
  expect(takeRenderAttempt('title', 'user-2', URL, BODY).key).not.toBe(first.key)
  expect(takeRenderAttempt('framing', 'user-1', URL, BODY).key).not.toBe(first.key)
  expect(takeRenderAttempt('title', 'user-1', '/api/other', BODY).key).not.toBe(first.key)
  expect(takeRenderAttempt('title', 'user-1', URL, BODY + ' ').key).not.toBe(first.key)
})

it('adopts a matching anonymous attempt when identity becomes known', () => {
  const storage = memoryStorage()
  vi.stubGlobal('sessionStorage', storage)
  const anon = takeRenderAttempt('title', null, URL, BODY)
  takeRenderAttempt('title', null, URL, '{"clipId":"clip-2"}')
  const adopted = takeRenderAttempt('title', 'user-1', URL, BODY)
  expect(adopted.key).toBe(anon.key)
  expect(adopted.storageKey).toBe(renderAttemptStorageKey('title', 'user-1'))
  expect(JSON.parse(storage.data.get(renderAttemptStorageKey('title', 'user-1')) ?? '[]')).toHaveLength(1)
  expect(JSON.parse(storage.data.get(renderAttemptStorageKey('title', null)) ?? '[]')).toHaveLength(1)
})

it('clears only the selected key and leaves sibling renders intact', () => {
  const storage = memoryStorage()
  vi.stubGlobal('sessionStorage', storage)
  const first = takeRenderAttempt('title', 'user-1', URL, BODY)
  const second = takeRenderAttempt('title', 'user-1', URL, '{"clipId":"clip-2"}')
  clearRenderAttempt(first)
  clearRenderAttempt(first)
  expect(JSON.parse(storage.data.get(second.storageKey) ?? '[]')).toEqual([
    { url: second.url, body: second.body, key: second.key },
  ])
  clearRenderAttempt(second)
  expect(storage.data.has(second.storageKey)).toBe(false)
})

it('does not throw when session storage is missing or inaccessible', () => {
  const denied = () => { throw new DOMException('denied', 'SecurityError') }
  vi.stubGlobal('sessionStorage', { getItem: denied, setItem: denied, removeItem: denied })
  expect(takeRenderAttempt('title', null, URL, BODY)).toEqual({
    storageKey: renderAttemptStorageKey('title'), key: expect.any(String), url: URL, body: BODY,
  })
  expect(() => clearRenderAttempt({ storageKey: renderAttemptStorageKey('title'), key: 'k' })).not.toThrow()
  vi.stubGlobal('sessionStorage', undefined)
  expect(() => takeRenderAttempt('title', null, URL, BODY)).not.toThrow()
})
