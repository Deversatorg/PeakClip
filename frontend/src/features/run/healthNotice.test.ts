// @vitest-environment node
import { expect, it } from 'vitest'
import { healthNotice } from './healthNotice'
import type { HealthState } from './healthStore'

const t = (_key: string, fallback: string) => fallback
const data = (patch: Record<string, unknown> = {}) => ({ ok: false, pilotPaused: false, ...patch })

it.each([
  ['ready', { status: 'ready', data: data({ ok: true }) }, null],
  ['unknown', { status: 'unknown', data: null }, null],
  ['paused', { status: 'paused', data: data({ ok: true, pilotPaused: true }) }, 'Новые задачи временно приостановлены. Готовые клипы и история доступны'],
  ['unavailable', { status: 'unavailable', data: data() }, 'Сервис сейчас не может нарезать клипы'],
  ['unconfirmed', { status: 'unconfirmed', data: null }, 'Сервис сейчас не может нарезать клипы'],
  ['missing tools', { status: 'unavailable', data: data({ missing_tools: ['ffmpeg', 'yt-dlp'] }) },
    'Не хватает инструментов: ffmpeg, yt-dlp. Пересоберите образ'],
] as const)('%s', (_name, health, text) => {
  const notice = healthNotice(health as HealthState, t)
  if (text === null) expect(notice).toBeNull()
  else expect(notice).toContain(text)
})
