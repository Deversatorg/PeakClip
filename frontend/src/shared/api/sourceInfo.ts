import { readJson } from './http'

export type SourcePlatform = 'youtube' | 'twitch' | 'kick' | 'twitch_clip'
export interface SourceInfo {
  id?: string
  title?: string
  duration?: number
  heatmap?: unknown
  audio_tracks?: unknown[]
  channel?: string
}

function sourceAddress(platform: SourcePlatform, url: string): string {
  const endpoint = platform === 'twitch_clip' ? '/api/twitch/clip-info' : `/api/${platform}/info`
  return `${endpoint}?url=${encodeURIComponent(url)}`
}

/** Совместимость M: YouTube читает JSON отказа, квота — только успешный ответ.
 * Исключения сети и чтения остаются у вызывающего, как до выноса. */
export async function fetchSourceInfoResponse(platform: SourcePlatform, url: string, readOnError = false) {
  const response = await fetch(sourceAddress(platform, url))
  const data = response.ok || readOnError ? await response.json() as SourceInfo | null : null
  return { ok: response.ok, status: response.status, data }
}

export type SourceReply =
  | { kind: 'ok'; data: SourceInfo }
  /** 401/403. detail `email_not_verified` (P b732e9c): почта ещё не подтверждена. */
  | { kind: 'unverified'; status: number; detail?: unknown }
  | { kind: 'limited' | 'busy'; status: number; retryAfter: number }
  | { kind: 'error'; status: number; reason: 'network' | 'body' | 'status'; detail?: unknown }

/** Для новой формы: Retry-After в секундах, максимум час; HTTP-date не принимается. */
export function sourceRetryAfter(raw: string | null, fallback: number): number {
  return raw !== null && /^\s*\d+\s*$/.test(raw) ? Math.min(Number(raw), 3600) : fallback
}

export async function fetchSourceInfo(platform: SourcePlatform, url: string, signal?: AbortSignal): Promise<SourceReply> {
  let response: Response
  try {
    response = signal
      ? await fetch(sourceAddress(platform, url), { signal })
      : await fetch(sourceAddress(platform, url))
  } catch {
    return { kind: 'error', reason: 'network', status: 0 }
  }
  const status = response.status
  if (status === 401 || status === 403) {
    const body = await readJson(response) as { detail?: unknown } | null
    return { kind: 'unverified', status, detail: body?.detail }
  }
  if (status === 429 || status === 503) return {
    kind: status === 429 ? 'limited' : 'busy', status,
    retryAfter: sourceRetryAfter(response.headers.get('Retry-After'), status === 429 ? 60 : 10),
  }
  const data = await readJson(response)
  if (!response.ok) return { kind: 'error', reason: 'status', status, detail: (data as { detail?: unknown } | null)?.detail }
  const info = data as SourceInfo | null
  if (!info || typeof info.duration !== 'number' || !Number.isFinite(info.duration) || info.duration <= 0) {
    return { kind: 'error', reason: 'body', status }
  }
  return { kind: 'ok', data: info }
}
