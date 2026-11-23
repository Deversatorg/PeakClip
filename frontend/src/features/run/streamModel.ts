import type { JobStatus } from '../../shared/api/jobTypes'

export function canStartStream(enabled: boolean | undefined, role: string | undefined): boolean {
  return enabled === true && role === 'admin'
}

export const STREAM_END_LABELS: Record<string, [string, string]> = {
  endlist: ['Эфир закончился', 'Stream ended'],
  playlist_404: ['Эфир закончился', 'Stream ended'],
  stream_ended: ['Эфир закончился', 'Stream ended'],
  user_stop: ['Остановлено вами', 'Stopped by you'],
  offline: ['Канал офлайн', 'Channel went offline'],
  broadcast_changed: ['Сменилась трансляция', 'Broadcast changed'],
  max_hours: ['Достигнут лимит 12 часов', '12-hour limit reached'],
  not_live: ['Канал не в эфире', 'Channel is offline'],
  watcher_lost: ['Запись прервалась', 'Recording interrupted'],
}

export interface StreamProgress {
  stage?: 'watching' | 'finishing' | 'done'
  broadcast_elapsed_s?: number | null
  elapsed_s?: number
  messages_per_minute?: number
  source?: string
  chat?: string
  quality?: { height: number; fps?: number; reason?: string } | null
  disk_low?: boolean
  moments?: { found: number; cutting: number; ready: number; skipped: number }
  end_reason?: string
  archive?: { url: string; broadcast_id: string | null; capture_offset_s: number | null } | null
}

export function streamProgress(snapshot: JobStatus | null): StreamProgress {
  return snapshot?.job?.kind === 'stream' ? snapshot.progress as unknown as StreamProgress : {}
}

export function streamJobLink(jobId: string) {
  return '/?streamJob=' + encodeURIComponent(jobId) + '#status-section'
}
