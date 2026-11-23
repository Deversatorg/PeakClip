import type { JobRequestBody } from '../../shared/api/jobTypes'

export type Platform = JobRequestBody['platform']
export type FormMode = JobRequestBody['mode']
export const STREAM_DENSITY = 10
export const STREAM_MAX_DURATION = 60
export const supportsStream = (platform: string) => platform === 'twitch' || platform === 'kick'
export type Method = 'off' | 'local_ml_only' | 'local_ml' | 'heuristic' | 'ollama'

/** Values entered by the person; no DOM, network, or translation state lives here. */
export interface RunFormState {
  url: string
  platform: Platform | ''
  mode: FormMode
  method: Method
  mlDepth: 'fast' | 'standard' | 'max'
  dualCut: boolean
  mlModel: 'active' | 'staged_v3'
  top: number
  candidateCount: number
  maxDuration: number
  ignoreStart: number
  ignoreEnd: number
  delay: number
  cutQuality: string
  vertical: string
  resolution: string
  seqStart: number
  seqStartText: string
  dynamicDuration: boolean
  sourceCredit: boolean
  audioLanguage?: string | null
  sourceStreamJobId?: string
  burnSubs?: boolean
  subtitleStyle?: string
}

// Новая форма стартует с умного отбора и автоматического кадра (P). Старая
// форма до переключателя читает свои значения из DOM через readFormState.
export const DEFAULT_FORM: RunFormState = {
  url: '', platform: '', mode: 'highlights', method: 'local_ml_only', mlDepth: 'standard', dualCut: false,
  mlModel: 'active', top: 5, candidateCount: 30, maxDuration: 45,
  ignoreStart: 300, ignoreEnd: 0, delay: 15, cutQuality: '', vertical: 'auto',
  resolution: '', seqStart: 0, seqStartText: '00:00:00',
  dynamicDuration: false, sourceCredit: false,
}

export const usesChatScan = (state: Pick<RunFormState, 'platform' | 'mode'>): boolean =>
  state.mode !== 'stream' && state.platform !== 'youtube' && !(state.platform === 'twitch' && state.mode === 'clip')

export const jobMode = (state: Pick<RunFormState, 'platform' | 'mode'>): FormMode =>
  state.mode === 'stream' ? supportsStream(state.platform) ? 'stream' : 'highlights'
    : state.platform === 'youtube'
      ? state.mode === 'clip' ? 'highlights' : state.mode
    : state.platform === 'twitch' && state.mode === 'clip' ? 'clip' : 'highlights'

export function reduceForm(state: RunFormState, patch: Partial<RunFormState>): RunFormState {
  const next = { ...state, ...patch }
  if (patch.platform !== undefined && patch.platform !== state.platform &&
    ((next.platform !== 'youtube' && next.mode === 'sequential') ||
     (next.platform !== 'twitch' && next.mode === 'clip'))) next.mode = 'highlights'
  if (next.mode === 'stream') {
    if (!supportsStream(next.platform)) next.mode = 'highlights'
    else {
      next.maxDuration = Math.min(STREAM_MAX_DURATION, next.maxDuration)
      if (next.vertical !== 'crop') next.vertical = 'off'
      next.resolution ||= '1080p'
    }
  }
  if (patch.url !== undefined && patch.url !== state.url || patch.platform !== undefined && patch.platform !== state.platform)
    next.sourceStreamJobId = undefined
  return next
}

export function visibleParts(state: Pick<RunFormState, 'platform' | 'mode'>) {
  const scan = usesChatScan(state)
  return {
    mode: state.platform !== 'kick', sequential: state.platform === 'youtube',
    clip: state.platform === 'twitch', where: scan, method: scan,
    quality: scan, clipLength: !(state.platform === 'twitch' && state.mode === 'clip'),
  }
}

export const isMl = (method: string): boolean => method === 'local_ml' || method === 'local_ml_only'

export function methodAvailable(method: string, devMode: boolean, localMlOk: boolean | null): boolean {
  if (isMl(method)) return localMlOk !== false
  if (method === 'heuristic' || method === 'ollama') return devMode
  return true
}

export function syncMethod(state: RunFormState, devMode: boolean, localMlOk: boolean | null): RunFormState {
  return methodAvailable(state.method, devMode, localMlOk) ? state : { ...state, method: 'off' }
}

export function rerankerValue(state: Pick<RunFormState, 'platform' | 'mode' | 'method' | 'dualCut'>, devMode: boolean): Method {
  if (!usesChatScan(state)) return 'off'
  return state.method === 'local_ml_only' && devMode && state.dualCut ? 'local_ml' : state.method
}

export function modelTrackValue(state: Pick<RunFormState, 'platform' | 'mode' | 'method' | 'dualCut' | 'mlModel'>,
  devMode: boolean, staged: { available: boolean; allowed: boolean } | null): 'active' | 'staged_v3' {
  return devMode && isMl(rerankerValue(state, devMode)) && staged?.available && staged.allowed
    ? state.mlModel : 'active'
}

export function poolBounds(reranker: string, top: number): [number, number] {
  return isMl(reranker) ? [Math.max(5, 2 * top), 10 * top] : [Math.max(5, top), 200]
}

const DEPTH_FACTOR = { fast: 4, standard: 6, max: 8 } as const

export function autoPool(state: Pick<RunFormState, 'top' | 'platform' | 'mode' | 'method' | 'dualCut' | 'mlDepth'>,
  devMode: boolean): number {
  const top = Math.max(1, state.top || 1)
  return isMl(rerankerValue(state, devMode))
    ? Math.max(5, DEPTH_FACTOR[state.mlDepth] * top)
    : Math.max(20, top)
}

export function parseStartTime(str: string): number | null {
  const parts = String(str || '').trim().split(':').map(p => p.trim())
  if (!parts.length || parts.some(p => p === '' || isNaN(+p))) return null
  let h = 0, m = 0, s = 0
  if (parts.length === 1) s = +parts[0]!
  else if (parts.length === 2) [m, s] = parts.map(Number) as [number, number]
  else if (parts.length === 3) [h, m, s] = parts.map(Number) as [number, number, number]
  else return null
  if (m >= 60 || s >= 60 || m < 0 || s < 0 || h < 0) return null
  return h * 3600 + m * 60 + s
}

export type FormIssue = { field: 'url' | 'looks' | 'candidateCount' | 'seqStartText';
  key: string; missing?: ('resolution' | 'cutQuality' | 'vertical')[]; min?: number; max?: number }

export function validateForm(state: RunFormState, devMode: boolean): FormIssue | null {
  if (!state.url.trim()) return { field: 'url', key: 'err_no_url' }
  if (state.mode === 'stream' && state.maxDuration < 5) return { field: 'looks', key: 'stream_duration_range' }
  const missing: NonNullable<FormIssue['missing']> = []
  if (!state.resolution) missing.push('resolution')
  if (usesChatScan(state) && !state.cutQuality) missing.push('cutQuality')
  if (!state.vertical) missing.push('vertical')
  if (missing.length) return { field: 'looks', key: 'err_looks_missing', missing }
  if (usesChatScan(state)) {
    const [min, max] = poolBounds(rerankerValue(state, devMode), state.top || 1)
    if (state.candidateCount < min || state.candidateCount > max)
      return { field: 'candidateCount', key: 'err_pool_range', min, max }
  }
  if (state.platform === 'youtube' && state.mode === 'sequential' && parseStartTime(state.seqStartText) === null)
    return { field: 'seqStartText', key: 'err_seq_start' }
  return null
}

export function canStart(state: { healthReady: boolean; sending: boolean; watching: boolean; quotaBlocked: boolean }): boolean {
  return state.healthReady && !state.sending && !state.watching && !state.quotaBlocked
}

export function buildJobBody(state: RunFormState, devMode: boolean,
  staged: { available: boolean; allowed: boolean } | null): JobRequestBody {
  const live = jobMode(state) === 'stream'
  return {
    ...(live ? { density: STREAM_DENSITY } : {}),
    ...(state.sourceStreamJobId && !live ? { source_stream_job_id: state.sourceStreamJobId } : {}),
    ...(state.burnSubs !== undefined ? { burn_subs: state.burnSubs } : {}),
    ...(state.subtitleStyle ? { subtitle_style: state.subtitleStyle } : {}),
    url: state.url.trim(), top: state.platform === 'twitch' && state.mode === 'clip' ? 1 : state.top,
    candidate_count: state.candidateCount, reranker: rerankerValue(state, devMode),
    model_track: modelTrackValue(state, devMode, staged), comparison_mode: false,
    max_duration: live ? Math.min(STREAM_MAX_DURATION, state.maxDuration) : state.maxDuration,
    ignore_start: state.platform === 'youtube' ? 0 : state.ignoreStart,
    ignore_end: state.platform === 'youtube' ? 0 : state.ignoreEnd,
    delay_compensation: state.delay, use_asr: true, refine: state.cutQuality === 'deep',
    vertical: live && state.vertical !== 'crop' ? 'off' : state.vertical, resolution: state.resolution, asr_model: 'large-v3-turbo',
    platform: state.platform as Platform, mode: jobMode(state), seq_start: state.seqStart,
    dynamic_duration: state.dynamicDuration, source_credit: state.sourceCredit,
    audio_language: state.audioLanguage,
  }
}
