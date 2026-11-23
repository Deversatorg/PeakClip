/** Транспорт здоровья. Legacy читает тело даже при не-OK; новая форма требует
 * подтверждённого HTTP-ответа и булевых полей. Разбор не меняет старый экран. */
export interface Health {
  ok: boolean
  pilotPaused: boolean
  auth?: boolean
  stream?: boolean
  [key: string]: unknown
}

// M не отдаёт pilotPaused. При интеграции P переключить на true вместе с его эталонами.
export const REQUIRE_PILOT_PAUSED = false

export async function fetchHealthResponse() {
  const response = await fetch('/api/health')
  return { ok: response.ok, status: response.status, data: await response.json() as unknown }
}

export type HealthReply =
  | { kind: 'confirmed'; data: Health }
  | { kind: 'unconfirmed'; reason: 'network' | 'body' | 'status'; status: number }

export async function fetchHealth(requirePilotPaused = REQUIRE_PILOT_PAUSED): Promise<HealthReply> {
  let response
  try {
    response = await fetchHealthResponse()
  } catch (error) {
    return { kind: 'unconfirmed', reason: error instanceof SyntaxError ? 'body' : 'network', status: 0 }
  }
  if (!response.ok) return { kind: 'unconfirmed', reason: 'status', status: response.status }
  const data = response.data as Partial<Health> | null
  if (!data || typeof data.ok !== 'boolean'
    || (requirePilotPaused || data.pilotPaused !== undefined) && typeof data.pilotPaused !== 'boolean') {
    return { kind: 'unconfirmed', reason: 'body', status: response.status }
  }
  return { kind: 'confirmed', data: { ...data, ok: data.ok, pilotPaused: data.pilotPaused ?? false } }
}
