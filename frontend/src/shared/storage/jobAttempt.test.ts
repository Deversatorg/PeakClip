// @vitest-environment node
import { afterEach, expect, it, vi } from 'vitest'
import { clearJobAttempt, jobAttemptKey, takeJobAttempt } from './jobAttempt'

// Попытка запуска в sessionStorage (P02): тот же адрес и тело — тот же ключ
// идемпотентности, другое тело — новый, исход ясен — запись снята. Формат записи
// прежний, его читает и старая, и новая форма.

const URL = '/api/jobs'
const BODY = '{"url":"https://www.twitch.tv/videos/1","top":3}'

function memoryStorage(seed: Record<string, string> = {}) {
  const data = new Map(Object.entries(seed))
  return {
    data,
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

it('имя записи: аккаунт или anon', () => {
  expect(jobAttemptKey('u-1')).toBe('peakclip:job-attempt:u-1')
  expect(jobAttemptKey(null)).toBe('peakclip:job-attempt:anon')
  expect(jobAttemptKey(undefined)).toBe('peakclip:job-attempt:anon')
  expect(jobAttemptKey('')).toBe('peakclip:job-attempt:anon')
})

it('тот же адрес и тело — та же попытка; запись лежит в прежнем формате {url, body, key}', () => {
  const storage = memoryStorage()
  vi.stubGlobal('sessionStorage', storage)
  const first = takeJobAttempt('u-1', URL, BODY)
  const again = takeJobAttempt('u-1', URL, BODY)
  expect(again).toEqual(first)
  expect(first.key).toMatch(/^[0-9a-f-]{36}$/)
  expect(JSON.parse(storage.data.get('peakclip:job-attempt:u-1') ?? 'null')).toEqual({ url: URL, body: BODY, key: first.key })
})

it('другое тело или другой адрес — новый ключ, старая запись заменена', () => {
  const storage = memoryStorage()
  vi.stubGlobal('sessionStorage', storage)
  const first = takeJobAttempt('u-1', URL, BODY)
  const other = takeJobAttempt('u-1', URL, BODY + ' ')
  expect(other.key).not.toBe(first.key)
  expect(takeJobAttempt('u-1', '/api/other', BODY + ' ').key).not.toBe(other.key)
  expect(storage.data.size).toBe(1)
})

it('попытки разных владельцев не мешают друг другу', () => {
  const storage = memoryStorage()
  vi.stubGlobal('sessionStorage', storage)
  const a = takeJobAttempt('a', URL, BODY)
  const b = takeJobAttempt('b', URL, BODY)
  expect(a.key).not.toBe(b.key)
  expect(takeJobAttempt('a', URL, BODY)).toEqual(a)
  expect([...storage.data.keys()].sort()).toEqual(['peakclip:job-attempt:a', 'peakclip:job-attempt:b'])
})

it('мусор в хранилище (не JSON, null, чужая форма) — новая попытка, исключения нет', () => {
  for (const junk of ['{oops', 'null', '5', '[]', '{}', '"x"']) {
    vi.stubGlobal('sessionStorage', memoryStorage({ 'peakclip:job-attempt:u-1': junk }))
    const attempt = takeJobAttempt('u-1', URL, BODY)
    expect(attempt, junk).toEqual({ url: URL, body: BODY, key: expect.any(String) })
  }
})

it('снять попытку: запись уходит, повторное снятие и снятие чужой безвредны', () => {
  const storage = memoryStorage()
  vi.stubGlobal('sessionStorage', storage)
  takeJobAttempt('u-1', URL, BODY)
  takeJobAttempt('u-2', URL, BODY)
  clearJobAttempt('u-1')
  clearJobAttempt('u-1')
  clearJobAttempt('nobody')
  expect([...storage.data.keys()]).toEqual(['peakclip:job-attempt:u-2'])
  clearJobAttempt(null)
})

it('сбой хранилища (чтение, запись, снятие бросают) — попытка есть, запуск не падает', () => {
  const denied = () => {
    throw new DOMException('denied', 'SecurityError')
  }
  vi.stubGlobal('sessionStorage', { getItem: denied, setItem: denied, removeItem: denied })
  const attempt = takeJobAttempt('u-1', URL, BODY)
  expect(attempt).toEqual({ url: URL, body: BODY, key: expect.any(String) })
  expect(() => clearJobAttempt('u-1')).not.toThrow()
})

it('хранилища нет вовсе (приватный режим, окружение без sessionStorage) — то же самое', () => {
  vi.stubGlobal('sessionStorage', undefined)
  expect(takeJobAttempt(null, URL, BODY)).toEqual({ url: URL, body: BODY, key: expect.any(String) })
  expect(() => clearJobAttempt(null)).not.toThrow()
})

it('нет crypto.randomUUID — ключ запасной, два вызова дают разные', () => {
  vi.stubGlobal('sessionStorage', memoryStorage())
  vi.stubGlobal('crypto', undefined)
  const first = takeJobAttempt('a', URL, BODY).key
  const second = takeJobAttempt('b', URL, BODY).key
  expect(first).toMatch(/^[0-9a-z]+$/)
  expect(first).not.toBe(second)
})
