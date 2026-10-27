import { useCallback, useEffect, useRef, useState } from 'react'
import { fetchSourceInfo, type SourceInfo, type SourcePlatform, type SourceReply } from '../../shared/api/sourceInfo'

export interface SourceInfoState {
  data: SourceInfo | null
  loading: boolean
  error: SourceReply | null
  retry: () => void
}

/** Loads preview metadata once per trimmed platform/URL, with explicit retries. */
export function useSourceInfo(urlValue: string, platform: SourcePlatform = 'youtube'): SourceInfoState {
  const url = urlValue.trim()
  const requestId = useRef(0)
  const retryDeadline = useRef(0)
  const [attempt, setAttempt] = useState(0)
  const [state, setState] = useState<Omit<SourceInfoState, 'retry'>>({ data: null, loading: false, error: null })

  const retry = useCallback(() => setAttempt(value => value + 1), [])

  useEffect(() => {
    const id = ++requestId.current
    retryDeadline.current = 0
    let active = true
    let retryTimer: ReturnType<typeof setTimeout> | undefined
    const controller = new AbortController()
    const onAccount = () => retry()
    const onFocus = () => {
      const remaining = retryDeadline.current - Date.now()
      if (remaining <= 0 && retryDeadline.current > 0) {
        if (retryTimer) clearTimeout(retryTimer)
        retryDeadline.current = 0
        retry()
      }
    }

    if (!url) {
      setState({ data: null, loading: false, error: null })
      return () => { active = false }
    }
    setState({ data: null, loading: true, error: null })
    void fetchSourceInfo(platform, url, controller.signal).catch(() => ({ kind: 'error', reason: 'body', status: 0 } as const)).then(reply => {
      if (!active || requestId.current !== id) return
      if (reply.kind === 'ok') setState({ data: reply.data, loading: false, error: null })
      else {
        setState({ data: null, loading: false, error: reply })
        if ((reply.kind === 'limited' || reply.kind === 'busy') && reply.retryAfter > 0) {
          retryDeadline.current = Date.now() + reply.retryAfter * 1000
          retryTimer = setTimeout(() => {
            retryDeadline.current = 0
            retry()
          }, reply.retryAfter * 1000)
        }
      }
    })

    window.addEventListener('peakclip:account', onAccount)
    window.addEventListener('focus', onFocus)
    return () => {
      active = false
      controller.abort()
      if (retryTimer) clearTimeout(retryTimer)
      window.removeEventListener('peakclip:account', onAccount)
      window.removeEventListener('focus', onFocus)
    }
  // attempt and state.error deliberately initiate retries; each effect owns one request.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url, platform, attempt])

  return { ...state, retry }
}
