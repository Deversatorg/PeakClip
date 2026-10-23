import { fetchSourceInfoResponse } from './sourceInfo'

export interface Account {
  name: string
  email: string
  createdAt: string
  role: string
  plan: string
  emailVerified: boolean
  [key: string]: unknown
}

export interface Quota {
  unlimited: boolean
  plan: { id: string; title: string; monthlyMinutes: number; maxVodMinutes: number; maxClips: number; maxHeight: number; retentionDays: number }
  remainingMinutes: number
  usedMinutes: number
  reservedMinutes: number
  resetsAt: string
}

/** needsAccount проверяет только статус: тело не должно задерживать окно входа.
 * Сбой сети бросается, чтобы будущий владелец состояния не принимал его за гостя. */
export async function fetchMe(statusOnly = false, signal?: AbortSignal): Promise<{ status: number; data: Account | null }> {
  const response = await fetch('/api/auth/me', signal ? { signal } : undefined)
  return { status: response.status, data: !statusOnly && response.ok ? await response.json() as Account : null }
}

export async function fetchQuota(headers: Record<string, string> = {}): Promise<Quota | null> {
  const response = await fetch('/api/account/quota', { headers })
  return response.ok ? await response.json() as Quota : null
}

// Клип — тот же транспорт метаданных, с отдельным маршрутом, без копии запроса.
export async function fetchClipInfo(url: string) {
  return (await fetchSourceInfoResponse('twitch_clip', url)).data
}
