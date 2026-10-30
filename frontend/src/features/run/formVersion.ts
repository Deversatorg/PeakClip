export type RunFormVersion = 'react' | 'legacy'

/** Порция 4 интеграции production (решение владельца 2026-10-29): форма по
 * умолчанию — React. Старая открывается только явным ?runForm=legacy и уйдёт
 * вместе с legacy.js; в неё P-поведение не переносится. */
export const DEFAULT_RUN_FORM: RunFormVersion = 'react'

const STORAGE_KEY = 'peakclip:run-form'

function isRunFormVersion(value: string | null): value is RunFormVersion {
  return value === 'react' || value === 'legacy'
}

export function resolveRunFormVersion(): RunFormVersion {
  if (typeof window === 'undefined') return DEFAULT_RUN_FORM

  let queryValue: string | null = null
  try {
    queryValue = new URLSearchParams(window.location.search).get('runForm')
  } catch {
    // A malformed or unavailable location should fall through to storage.
  }

  if (queryValue === 'default') {
    try {
      window.localStorage.removeItem(STORAGE_KEY)
    } catch {
      // Storage can be disabled; the query still selects the default.
    }
    return DEFAULT_RUN_FORM
  }

  if (isRunFormVersion(queryValue)) {
    try {
      window.localStorage.setItem(STORAGE_KEY, queryValue)
    } catch {
      // The query still selects the requested version when persistence fails.
    }
    return queryValue
  }

  try {
    const storedValue = window.localStorage.getItem(STORAGE_KEY)
    if (isRunFormVersion(storedValue)) return storedValue
  } catch {
    // Storage can be disabled or unavailable in restricted browser contexts.
  }

  return DEFAULT_RUN_FORM
}
