import { isNativeVertical } from '../clip-editor/clipCardModel'
import { isTerminalJob } from './jobStatus'
import type { EditorRunSnapshotStore, RunClip } from './editorRunSnapshot'

/* Приём результатов прогона для окна правки страницы (порция 6.1б).

   React-страница прогона владеет прогрессом, логом и опросом. Сюда приходят
   три сигнала результата (editorResultChannel): новый запуск или возвращение
   к идущему прогону (reset), промежуточный ответ (snapshot) и последний ответ
   (settle). Контроллер решает, что из них следует для окна: сменился ли
   прогон, пора ли перерисовать клипы, что сказать по итогу. Карточки,
   хранилища по ключу карточки, график и правила набора — порты страницы. */

export interface RunReply {
  status?: string | null
  run_id?: string | null
  job?: { kind?: string }
  run_status?: string | null
  degradation_reason?: string
  plot_url?: string | null
  clips?: (RunClip & { subtitle_lines?: unknown; vertical_url?: string | null; vertical_mode?: string | null })[] | null
  progress?: {
    vod?: { duration?: number | null } | null
    signal?: unknown
    moments?: unknown
  } | null
  [key: string]: unknown
}

export interface RunExpect {
  platform?: string
  burnSubs?: boolean
  vertical?: string
}

export interface RunResultsPorts {
  snapshot: EditorRunSnapshotStore
  /** Новый запуск: окно и всё состояние карточек — с чистого листа. */
  resetView(platform: string): void
  /** Пришёл другой прогон: карточки и состояние ручек прошлого уходят. */
  clearJob(): void
  peaks: {
    setVodDuration(duration: number): void
    setSignal(signal: unknown): void
    setMoments(moments: unknown): void
  }
  renderClips(clips: RunClip[], partial: boolean): void
  /** Прогон закончился любым исходом: правила набора (settleRun). */
  settleRun(data: RunReply): void
  plot(url: string | null | undefined): void
  banner(kind: 'partial' | 'partial_chat' | 'no_subs'): void
  noMoments(): void
}

export function createRunResults(ports: RunResultsPorts) {
  const { snapshot } = ports
  let runId: string | null = null
  let rendered = 0          // сколько клипов уже показано промежуточными ответами
  let burnSubs = false      // что просили в последнем запуске — для проверки итога
  let vertical = 'off'      // и какой формат: клипы сверяют его с тем, что вышло

  function takeSnapshot(jobId: string, data: RunReply): void {
    if (snapshot.jobId && snapshot.jobId !== jobId) {
      ports.clearJob()
      rendered = 0
    }
    snapshot.setJob(jobId)
    if (data.run_id) runId = data.run_id
    else if (data.job?.kind === 'stream') runId = jobId
    const progress = data.progress || {}
    if (progress.vod && progress.vod.duration) ports.peaks.setVodDuration(progress.vod.duration)
    if (progress.signal) ports.peaks.setSignal(progress.signal)
    if (data.job?.kind !== 'stream' && progress.moments) ports.peaks.setMoments(progress.moments)
    if (!Array.isArray(data.clips)) return
    // Пока нарезка идёт, клипы перерисовываются, только когда их стало больше
    // или меньше: каждый опрос перерисовывать незачем.
    if (!isTerminalJob(data.status) && data.clips.length && data.clips.length !== rendered) {
      rendered = data.clips.length
      ports.renderClips(data.clips, true)
    }
  }

  return {
    get runId(): string | null { return runId },
    get vertical(): string { return vertical },
    get wantVertical(): boolean { return !!vertical && vertical !== 'off' },

    reset({ platform, burnSubs: subs, vertical: format }: RunExpect = {}): void {
      burnSubs = !!subs
      vertical = format || 'off'
      snapshot.setJob(null)
      runId = null
      rendered = 0
      ports.resetView(platform || '')
      // Набор нового прогона пополняется до самого конца. Признак частичного
      // списка не трогается: следующий ответ задаст его сам.
      snapshot.setClips([], snapshot.partial)
    },

    snapshot(jobId: string | null | undefined, data: RunReply | null | undefined): void {
      if (!jobId || !data) return
      takeSnapshot(jobId, data)
    },

    settle(jobId: string | null | undefined, data: RunReply | null | undefined): void {
      if (!jobId || !data) return
      takeSnapshot(jobId, data)
      ports.settleRun(data)
      if (data.status === 'done') {
        ports.plot(data.plot_url)
        if (data.run_status === 'partial') {
          ports.banner(data.degradation_reason === 'twitch_chat_incomplete' ? 'partial_chat' : 'partial')
        }
        else if (burnSubs && Array.isArray(data.clips) && data.clips.length &&
          data.clips.every(c => !c.subtitle_lines)) ports.banner('no_subs')
      }
      if (Array.isArray(data.clips)) {
        rendered = data.clips.length
        ports.renderClips(data.clips, false)
        if (data.status === 'done' && !data.clips.length) ports.noMoments()
      }
    },

    /** Окно из истории открывает законченный прогон целиком (historyOpen). */
    openFinished(jobId: string, data: RunReply): RunClip[] {
      const clips = data.clips || []
      if (snapshot.jobId !== jobId) ports.clearJob()
      snapshot.setJob(jobId)
      runId = data.run_id || null
      ports.settleRun(data)
      // Какой формат заказывали, ответ не говорит; «9:16 не вышло» имеет
      // смысл, только если вертикаль у прогона вообще есть.
      vertical = clips.some(c => c.vertical_url || isNativeVertical(c)) ? 'auto' : 'off'
      rendered = clips.length
      return clips
    },
  }
}

export type RunResults = ReturnType<typeof createRunResults>
