import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { fetchQuota } from '../../shared/api/account'
import { fetchSourceInfoResponse, type SourcePlatform } from '../../shared/api/sourceInfo'
import { quotaErrorText, quotaHint } from '../../quota.js'
import { useI18n } from '../../useI18n'
import { devHeaders } from '../../quotaForm.js'
import type { Quota } from '../../shared/api/account'

export interface QuotaInput {
  platform: 'youtube' | 'twitch' | 'kick'
  mode: string
  url: string
  ignoreStart?: number | string
  ignoreEnd?: number | string
  /** YouTube preview already owns this lookup; null means it has no duration yet. */
  sourceDuration?: number | null
}

export interface QuotaLimits {
  maxClips: number
  maxHeight: number
}

const emptyLimits: QuotaLimits = { maxClips: 20, maxHeight: 1080 }

function clipMode(input: QuotaInput) {
  return input.platform === 'twitch' && input.mode === 'clip'
}

function sourceLooksValid(input: QuotaInput) {
  if (input.mode === 'stream') return false
  const url = input.url.trim()
  if (input.platform === 'youtube') return /(youtube\.com|youtu\.be)/i.test(url)
  if (input.platform === 'kick') {
    return /^(?:https?:\/\/)?(?:www\.)?kick\.com\/[^/]+\/videos\/[0-9a-f-]{36}(?:[/?#]|$)/i.test(url)
  }
  return clipMode(input)
    ? /(clips\.twitch\.tv\/[\w-]+|twitch\.tv\/(?:[^/?#]+\/)?clip\/[\w-]+)/i.test(url)
    : /twitch\.tv\/videos\/\d+/i.test(url)
}

function sourceType(input: QuotaInput): SourcePlatform {
  return clipMode(input) ? 'twitch_clip' : input.platform
}

/** Quota state and source-duration lookup for the React run form. */
export function useQuota(input: QuotaInput) {
  const platform = input.platform
  const mode = input.mode
  const urlValue = input.url
  const ignoreStart = input.ignoreStart
  const ignoreEnd = input.ignoreEnd
  const sourceDuration = input.sourceDuration
  const { t, lang } = useI18n()
  const [quota, setQuota] = useState<Quota | null>(null)
  const [duration, setDuration] = useState<number | null>(null)
  const requestId = useRef(0)
  const quotaRequestId = useRef(0)
  const mounted = useRef(false)
  const durationKey = useRef('')

  const refreshQuota = useCallback(async () => {
    const id = ++quotaRequestId.current
    let value: Quota | null = null
    try { value = await fetchQuota(devHeaders() as Record<string, string>) } catch { /* unavailable quota behaves like guest */ }
    if (mounted.current && id === quotaRequestId.current) setQuota(value)
    return value
  }, [])

  useEffect(() => {
    mounted.current = true
    const onAccount = () => { void refreshQuota() }
    const onDevMode = () => { void refreshQuota() }
    window.addEventListener('peakclip:account', onAccount)
    window.addEventListener('peakclip:devmode', onDevMode)
    void refreshQuota()
    return () => {
      mounted.current = false
      window.removeEventListener('peakclip:account', onAccount)
      window.removeEventListener('peakclip:devmode', onDevMode)
    }
  }, [refreshQuota])

  useEffect(() => {
    const id = ++requestId.current
    let active = true
    if (platform === 'youtube' && sourceDuration !== undefined) {
      durationKey.current = ''
      // The preview is the sole source metadata request for this URL.
      // oxlint-disable-next-line react/set-state-in-effect
      setDuration(sourceDuration)
      return () => { active = false }
    }
    const currentInput = { platform, mode, url: urlValue }
    const url = urlValue.trim()
    if (!quota || !url || !sourceLooksValid(currentInput)) {
      durationKey.current = ''
      // The rendered quota hint must drop immediately when the source is cleared.
      // oxlint-disable-next-line react/set-state-in-effect
      setDuration(null)
      return () => { active = false }
    }
    const key = `${sourceType(currentInput)}:${url}`
    if (durationKey.current === key) return
    const timer = setTimeout(async () => {
      try {
        const { data } = await fetchSourceInfoResponse(sourceType(currentInput), url)
        if (!active || id !== requestId.current) return
        const next = data?.duration ? Number(data.duration) : null
        setDuration(next)
        durationKey.current = next ? key : ''
      } catch {
        if (active && id === requestId.current) {
          setDuration(null)
          durationKey.current = ''
        }
      }
    }, 700)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [platform, mode, urlValue, quota, sourceDuration])

  const ignore = useMemo(() => platform === 'youtube' || clipMode({ platform, mode, url: urlValue })
    ? { start: 0, end: 0 }
    : { start: Number(ignoreStart) || 0, end: Number(ignoreEnd) || 0 },
  [platform, mode, urlValue, ignoreStart, ignoreEnd])
  const hint = useMemo(() => mode === 'stream' ? null : quotaHint(quota, duration, ignore, t, lang), [mode, quota, duration, ignore, t, lang])
  // Ответ без тарифа (пустой, неполный) — форма без потолков, а не падение страницы.
  const plan = quota && !quota.unlimited ? quota.plan : null
  const limits = plan && Number.isFinite(plan.maxClips) && Number.isFinite(plan.maxHeight)
    ? { maxClips: plan.maxClips, maxHeight: plan.maxHeight }
    : emptyLimits

  return {
    quota,
    duration,
    hint,
    limits,
    refreshQuota,
    quotaBlock: hint?.level === 'block' ? hint.text : '',
    quotaRefusal: (detail: unknown) => quotaErrorText(detail, t, lang),
  }
}
