import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_RUN_FORM, resolveRunFormVersion } from './formVersion'

const STORAGE_KEY = 'peakclip:run-form'
const originalStorage = Object.getOwnPropertyDescriptor(window, 'localStorage')
const values = new Map<string, string>()
const storage = {
  getItem: (key: string) => values.get(key) ?? null,
  setItem: (key: string, value: string) => { values.set(key, value) },
  removeItem: (key: string) => { values.delete(key) },
  clear: () => { values.clear() },
  key: (index: number) => [...values.keys()][index] ?? null,
  get length() { return values.size },
} satisfies Storage

beforeEach(() => {
  values.clear()
  Object.defineProperty(window, 'localStorage', { configurable: true, value: storage })
})

function setQuery(search: string) {
  window.history.replaceState({}, '', `/${search}`)
}

afterEach(() => {
  window.history.replaceState({}, '', '/')
  window.localStorage.clear()
  vi.restoreAllMocks()
  if (originalStorage) Object.defineProperty(window, 'localStorage', originalStorage)
})

describe('resolveRunFormVersion', () => {
  it('uses legacy by default', () => {
    expect(DEFAULT_RUN_FORM).toBe('legacy')
    expect(resolveRunFormVersion()).toBe('legacy')
  })

  it.each(['react', 'legacy'] as const)('query %s selects and persists the version', version => {
    setQuery(`?runForm=${version}`)

    expect(resolveRunFormVersion()).toBe(version)
    expect(window.localStorage.getItem(STORAGE_KEY)).toBe(version)
  })

  it('query default clears the saved choice and returns the default', () => {
    window.localStorage.setItem(STORAGE_KEY, 'react')
    setQuery('?runForm=default')

    expect(resolveRunFormVersion()).toBe(DEFAULT_RUN_FORM)
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull()
  })

  it('uses a valid saved version when the query is absent or invalid', () => {
    window.localStorage.setItem(STORAGE_KEY, 'react')
    expect(resolveRunFormVersion()).toBe('react')

    setQuery('?runForm=other')
    expect(resolveRunFormVersion()).toBe('react')
  })

  it('ignores invalid saved values', () => {
    window.localStorage.setItem(STORAGE_KEY, 'other')

    expect(resolveRunFormVersion()).toBe(DEFAULT_RUN_FORM)
  })

  it('returns the query choice when persistence fails', () => {
    setQuery('?runForm=react')
    vi.spyOn(window.localStorage, 'setItem').mockImplementation(() => {
      throw new DOMException('Storage disabled', 'SecurityError')
    })

    expect(resolveRunFormVersion()).toBe('react')
  })

  it('falls back to the default when storage reads fail', () => {
    vi.spyOn(window.localStorage, 'getItem').mockImplementation(() => {
      throw new DOMException('Storage disabled', 'SecurityError')
    })

    expect(resolveRunFormVersion()).toBe(DEFAULT_RUN_FORM)
  })
})
