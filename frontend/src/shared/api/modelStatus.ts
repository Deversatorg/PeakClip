export interface ModelStatus {
  available?: boolean
  allowed?: boolean
  reason?: string
  [key: string]: unknown
}

/** Ошибку сети/JSON обрабатывает вызывающий; не-OK, как в M, даёт пустой статус. */
export async function fetchModelStatus(track: 'active' | 'staged_v3', headers: Record<string, string> = {}): Promise<ModelStatus> {
  const response = await fetch(`/api/model/status?track=${encodeURIComponent(track)}`, { headers })
  return response.ok ? await response.json() as ModelStatus : {}
}
