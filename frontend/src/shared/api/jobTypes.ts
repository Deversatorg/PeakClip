/* Типы заданий: что сервер присылает про задание и что уходит в него при запуске.

   Формы сняты эталонами frontend/test/fixtures/api/m/jobs/ (40-api-responses.md,
   4.2 и 4.5). В работе страницы модуль пуст: только типы. */

import type { ClipOp } from './clipOps'

/**
 * Статус задания. `publishing` (W01) — активный, как `queued` и `running`:
 * тип зарезервирован, поведения под него в этом модуле нет (эталонов W01 пока
 * нет, они появятся после коммита автора).
 */
export type JobStatusValue = 'queued' | 'running' | 'publishing' | 'done' | 'error' | 'cancelled'

/** Стадия прогресса (src/progress.py, _STAGE_RANGES). */
export type JobStage =
  | 'idle'
  | 'resolving'
  | 'scanning'
  | 'scoring'
  | 'refining'
  | 'moments'
  | 'cutting'
  | 'done'
  | 'error'
  | 'cancelled'

/** Тело POST /api/jobs, как его собирает форма запуска (buildJobBody; 21 поле; JobRequest в schemas.py). */
export interface JobRequestBody {
  url: string
  top: number
  candidate_count: number
  reranker: string
  /** staged_v3 уходит только в режиме разработчика и с разрешения сервера. */
  model_track: 'active' | 'staged_v3'
  comparison_mode: boolean
  max_duration: number
  ignore_start: number
  ignore_end: number
  delay_compensation: number
  use_asr: boolean
  refine: boolean
  vertical: string
  resolution: string
  asr_model: string
  platform: 'twitch' | 'youtube' | 'kick'
  /** clip — «Готовый клип», только Twitch. */
  mode: 'highlights' | 'sequential' | 'clip' | 'stream'
  density?: number
  source_stream_job_id?: string
  burn_subs?: boolean
  subtitle_style?: string
  seq_start: number
  dynamic_duration: boolean
  source_credit: boolean
  /** Omitted when source preview has no applicable dubbing choice (legacy wire format). */
  audio_language?: string | null
}

/** Параметры запуска, которые сервер отдаёт назад (jobs/store.PUBLIC_PARAMS). У дорезки пусты. */
export interface ActiveJobParams {
  url?: string
  platform?: string
  mode?: string
  top?: number
  burn_subs?: boolean
  vertical?: string
  subtitle_style?: string
  resolution?: string
  max_duration?: number
  density?: number
}

/**
 * Задание в описании сервера (`Describe`): `job` в ответе GET /api/jobs/active
 * и в JobStatus. Имена как на проводе M. У P тот же GET /api/jobs/active
 * отдаёт то же, а компактный GET /api/account/active-job — другую, меньшую форму
 * (`jobId`, `status`, `platform`, `title`, `queuedAt`, `percent`): её приведение
 * к этой форме — при слиянии с production.
 */
export interface ActiveJob {
  job_id: string
  /** extend — дорезка готового прогона, parent_id указывает на прогон. */
  kind: 'run' | 'extend' | 'stream'
  parent_id: string | null
  status: JobStatusValue
  title: string
  queued_at: string
  /** null, пока задача стоит в очереди. */
  started_at: string | null
  finished_at: string | null
  params: ActiveJobParams
}

/** Момент (пик) в снимке прогресса. */
export interface JobMoment {
  index: number
  time: string
  z: number
  span: number
  chapter_title: string | null
  mode: string | null
  at: number
  percentile: number
  reactors: number
  from: number
  to: number
}

/** Снимок прогресса (src/progress.py). Пока задача в очереди, progress пуст: `{}`. */
export interface JobProgress {
  stage: JobStage
  label: string
  percent: number
  scan: { done: number; total: number; messages: number; phase: string }
  coverage: number
  moments: JobMoment[]
  signal: { duration: number; values: number[] }
  cutting: { current: number; total: number; label: string; step: string }
  vod: { title: string; duration: number }
}

/** Дорезка: активная или последняя. */
export interface JobExtension {
  id: string
  status: string
  error: string | null
  ops: ClipOp[]
}

/** Запись клипа результата: состав большой и в этом модуле не читается, поля — по месту использования. */
export type JobClip = Record<string, unknown>

/** Ответ GET /api/jobs/{id} (40-api-responses.md, 4.5). */
export interface JobStatus {
  status: JobStatusValue
  run_id: string | null
  progress: Partial<JobProgress>
  /** Строки журнала с позиции log_from; клиент возвращает log_total как следующий log_from. */
  log_lines: string[]
  log_total: number
  clips: JobClip[]
  plot_url: string | null
  error: string | null
  run_status: string | null
  degradation_reason: string
  comparison: unknown
  ranking_groups: unknown
  candidates: Record<string, unknown>
  feedback_submitted: boolean
  extension: JobExtension | null
  sequential: boolean
  /** Только M. */
  single_clip?: boolean
  job: ActiveJob
  /** Только P: `queue_lost` или null. */
  error_code?: string | null
}
