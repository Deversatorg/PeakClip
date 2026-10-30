import { useEffect, useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent, KeyboardEvent } from 'react'
import type { SourceInfo } from '../../shared/api/sourceInfo'
import type { RunFormState } from './formModel'
import { parseStartTime } from './formModel'
import { useI18n } from '../../useI18n'
import { formatTimelineTime, timelineSegments } from './timelineModel'

type Props = { state: RunFormState; sourceInfo: SourceInfo | null; loading: boolean; error: string | null;
  /** Своя подсказка шкалы вместо общей «введите вручную» (P b732e9c: почта не подтверждена). */
  errorHint?: string | null
  onChange: (patch: Partial<RunFormState>) => void }

function heatmapPath(raw: unknown, duration: number): string | null {
  if (!Array.isArray(raw) || !raw.length || duration <= 0) return null
  const points = raw.map((item: any) => ({
    time: (Number(item.start_time) + Number(item.end_time)) / 2,
    value: Number(item.value) || 0,
  })).filter(point => Number.isFinite(point.time))
  if (!points.length) return null
  const max = Math.max(...points.map(point => point.value), 1e-9)
  const min = Math.min(...points.map(point => point.value), 0)
  const range = max - min || 1
  return `M0,96 ${points.map(point => {
    const x = Math.max(0, Math.min(1000, point.time / duration * 1000))
    const y = 96 - (point.value - min) / range * 88
    return `L${x.toFixed(1)},${y.toFixed(1)}`
  }).join(' ')} L1000,96 Z`
}

function getYoutubeApi(): any { return (window as any).YT }

export default function SeqTimeline({ state, sourceInfo, loading, error, errorHint, onChange }: Props) {
  const { t } = useI18n()
  const duration = typeof sourceInfo?.duration === 'number' ? sourceInfo.duration : 0
  const videoId = sourceInfo?.id || ''
  const track = useRef<HTMLDivElement>(null)
  const playerHost = useRef<HTMLDivElement>(null)
  const player = useRef<any>(null)
  const playerTimer = useRef<number | null>(null)
  const [cursor, setCursor] = useState(state.seqStart)
  const cursorValue = useRef(state.seqStart)
  const [timeDraft, setTimeDraft] = useState(state.seqStartText)
  const [apiReady, setApiReady] = useState(!!getYoutubeApi()?.Player)
  const [playerReady, setPlayerReady] = useState(false)
  const drag = useRef<'start' | 'cursor' | null>(null)
  const segments = useMemo(() => timelineSegments(state.seqStart, duration, state.top, state.maxDuration),
    [state.seqStart, duration, state.top, state.maxDuration])
  const maxDuration = duration || 36000
  const heatPath = heatmapPath(sourceInfo?.heatmap, duration)
  const updateCursor = (seconds: number) => {
    cursorValue.current = seconds
    setCursor(seconds)
  }
  const setStart = (seconds: number) => {
    const value = Math.round(Math.max(0, Math.min(seconds, duration || seconds)))
    updateCursor(value)
    onChange({ seqStart: value, seqStartText: formatTimelineTime(value) })
  }
  const seek = (seconds: number) => {
    try { player.current?.seekTo?.(seconds, true) } catch { /* Embed may still be loading. */ }
  }

  useEffect(() => { updateCursor(state.seqStart) }, [state.seqStart])
  useEffect(() => { setTimeDraft(state.seqStartText) }, [state.seqStartText])

  // YouTube owns one global ready callback. Chain it for other integrations and
  // keep this component's listener inert after unmount.
  useEffect(() => {
    if (!videoId || !duration) return
    if (getYoutubeApi()?.Player) { setApiReady(true); return }
    let active = true
    const w = window as any
    const oldReady = w.onYouTubeIframeAPIReady
    const ready = () => {
      if (typeof oldReady === 'function') oldReady()
      if (active) setApiReady(!!getYoutubeApi()?.Player)
    }
    w.onYouTubeIframeAPIReady = ready
    if (!document.getElementById('seqYtApiScript')) {
      const script = document.createElement('script')
      script.id = 'seqYtApiScript'
      script.src = 'https://www.youtube.com/iframe_api'
      document.head.appendChild(script)
    }
    return () => {
      active = false
      if (w.onYouTubeIframeAPIReady === ready) w.onYouTubeIframeAPIReady = oldReady
    }
  }, [videoId, duration])

  useEffect(() => {
    if (!apiReady || !videoId || !playerHost.current || !getYoutubeApi()?.Player) return
    const YT = getYoutubeApi()
    let active = true
    setPlayerReady(false)
    player.current = new YT.Player(playerHost.current, {
      videoId,
      playerVars: { rel: 0, playsinline: 1, autoplay: 0, start: Math.floor(state.seqStart) },
      events: {
        onReady: () => { if (active) setPlayerReady(true) },
        onStateChange: (event: any) => {
          if (!active) return
          if (event.data === YT.PlayerState?.PLAYING && playerTimer.current === null) {
            playerTimer.current = window.setInterval(() => {
              if (drag.current) return
              try { updateCursor(player.current?.getCurrentTime?.() ?? state.seqStart) } catch { /* Player unloaded. */ }
            }, 200)
          } else if (event.data !== YT.PlayerState?.PLAYING && playerTimer.current !== null) {
            window.clearInterval(playerTimer.current)
            playerTimer.current = null
          }
        },
      },
    })
    return () => {
      active = false
      if (playerTimer.current !== null) window.clearInterval(playerTimer.current)
      playerTimer.current = null
      try { player.current?.destroy?.() } catch { /* Embed may already be gone. */ }
      player.current = null
    }
  // Recreate only when the source changes; start updates seek the existing player below.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiReady, videoId])

  useEffect(() => { if (playerReady) seek(state.seqStart) }, [state.seqStart, playerReady])

  const pointAt = (clientX: number) => {
    const rect = track.current?.getBoundingClientRect()
    if (!rect?.width) return state.seqStart
    return Math.max(0, Math.min(1, (clientX - rect.left) / rect.width)) * maxDuration
  }
  const pointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!duration) return
    event.preventDefault()
    const target = event.target as HTMLElement
    const isMarker = target.closest('.seqtl__marker') !== null
    drag.current = isMarker ? 'cursor' : 'start'
    const point = pointAt(event.clientX)
    if (isMarker) updateCursor(point)
    else { setStart(point); seek(point) }
    event.currentTarget.setPointerCapture?.(event.pointerId)
  }
  const pointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!drag.current) return
    const point = pointAt(event.clientX)
    if (drag.current === 'cursor') updateCursor(point)
    else setStart(point)
  }
  const pointerEnd = () => {
    if (drag.current === 'cursor') seek(cursorValue.current)
    else if (drag.current === 'start') seek(state.seqStart)
    drag.current = null
  }
  const onMarkerKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? 30 : 5
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault()
      const next = state.seqStart + (event.key === 'ArrowRight' ? step : -step)
      setStart(next); seek(next)
    }
  }
  const timeChange = (value: string) => {
    setTimeDraft(value)
    onChange({ seqStartText: value })
  }
  const summary = segments.length ? `${segments.length} × ${Math.max(5, state.maxDuration || 45)}с · ${formatTimelineTime(state.seqStart)}–${formatTimelineTime(segments.at(-1)!.end)}` : ''
  const detailVisible = !!duration && segments.length > 0 && (segments.at(-1)!.end - segments[0]!.start) / maxDuration < 0.12
  const detailStart = detailVisible ? Math.max(0, segments[0]!.start - Math.max((segments.at(-1)!.end - segments[0]!.start) * .08, 3)) : 0
  const detailEnd = detailVisible ? Math.min(duration, segments.at(-1)!.end + Math.max((segments.at(-1)!.end - segments[0]!.start) * .08, 3)) : 0
  const detailSpan = Math.max(1, detailEnd - detailStart)
  const hint = error ? errorHint || t('hint_seq_timeline_error', 'Не удалось получить данные видео. Время старта можно ввести вручную.')
    : loading ? t('hint_seq_timeline_loading', 'Загружаю данные видео…')
      : !duration ? t('hint_seq_timeline_empty', 'Вставь ссылку на YouTube-видео выше — появится шкала для выбора точки старта.')
        : !heatPath ? t('hint_seq_timeline_no_heatmap', 'У видео нет шкалы активности — время старта можно выбрать на ленте.') : ''

  return <div id="seqTimelineBlock" style={{ marginTop: 15 }}>
    {!!duration && !!videoId && <div className="seqtl__player" id="seqPlayerWrap">
      <div className="seqtl__player-frame" id="seqPlayerFrame"><div ref={playerHost} id="seqPlayer" />
        {!playerReady && <img className="seqtl__player-thumb is-visible" src={`https://i.ytimg.com/vi/${videoId}/hqdefault.jpg`} alt="" aria-hidden="true" />}</div>
      <button type="button" className="btn btn--ghost btn--sm seqtl__playerbtn seqtl__usebtn" id="seqUseHereBtn"
        onClick={() => { try { const current = player.current?.getCurrentTime?.(); if (Number.isFinite(current)) setStart(current) } catch { /* Not ready. */ } }}>
        {t('btn_seq_use_here', 'Взять текущий момент')}
      </button>
    </div>}
    <div className="seqtl">
      <div ref={track} className={`seqtl__track${duration ? '' : ' is-empty'}`} id="seqTrack"
        onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={pointerEnd} onPointerCancel={() => { drag.current = null }}>
        <div className="seqtl__heat" id="seqHeat" aria-hidden="true">{heatPath && <svg viewBox="0 0 1000 100" preserveAspectRatio="none"><path d={heatPath} fill="rgba(61,169,252,.28)" stroke="#3da9fc" strokeWidth="1.5" strokeOpacity=".85" vectorEffect="non-scaling-stroke" /></svg>}</div>
        <div className="seqtl__segs" id="seqSegs" aria-hidden="true">{segments.map(segment => <div key={segment.index} className="seqtl__seg"
          style={{ left: `${segment.start / maxDuration * 100}%`, width: `${Math.max(.6, (segment.end - segment.start) / maxDuration * 100)}%` }}><i>{segment.index}</i></div>)}</div>
        <div className="seqtl__marker" id="seqMarker" style={{ left: `${cursor / maxDuration * 100}%` }} tabIndex={duration ? 0 : -1} role="slider"
          aria-valuemin={0} aria-valuemax={duration || 0} aria-valuenow={Math.round(cursor)} aria-label={t('js_seq_marker_aria', 'Точка старта нарезки')}
          onKeyDown={onMarkerKey}><span className="seqtl__marker-pulse" aria-hidden="true" /></div>
      </div>
      <div className="seqtl__legend"><div className="seqtl__ticks" id="seqTicks" aria-hidden="true">{duration && Array.from({ length: 7 }, (_, i) => <span key={i}>{formatTimelineTime(duration * i / 6)}</span>)}</div>
        {duration > 0 && <span className="seqtl__cursortime" id="seqCursorTime" style={{ left: `${cursor / maxDuration * 100}%` }} aria-hidden="true">{formatTimelineTime(cursor)}</span>}</div>
      {hint && <p className={`seqtl__hint${error ? ' is-error' : ''}`} id="seqHint">{hint}</p>}
      {detailVisible && <div className="seqtl__detail" id="seqDetail">
        <p className="seqtl__detail-label">{t('lbl_seq_detail', 'Клипы крупным планом')}</p>
        <div className="seqtl__track seqtl__detailtrack" id="seqDetailTrack"><div className="seqtl__segs" id="seqDetailSegs" aria-hidden="true">{segments.map(segment => <div key={segment.index} className="seqtl__seg"
          style={{ left: `${(segment.start - detailStart) / detailSpan * 100}%`, width: `${(segment.end - segment.start) / detailSpan * 100}%` }}><i>{segment.index}</i></div>)}</div></div>
        <div className="seqtl__ticks" id="seqDetailTicks" aria-hidden="true">{Array.from({ length: 5 }, (_, i) => <span key={i}>{formatTimelineTime(detailStart + detailSpan * i / 4)}</span>)}</div>
      </div>}
    </div>
    <div className="gcard__row seqtl__foot"><span className="seqtl__summary" id="seqSummary">{summary}</span>
      <span className="seqtl__startin"><label htmlFor="seqStartText">{t('lbl_seq_start_manual', 'Старт')}</label>
        <input type="text" id="seqStartText" className="seqtl__timeinput" value={timeDraft} placeholder="чч:мм:сс" inputMode="numeric"
          autoComplete="off" spellCheck={false} onChange={event => timeChange(event.currentTarget.value)}
          onBlur={() => { const value = parseStartTime(timeDraft); if (value !== null) { setStart(value); seek(value) } else { const normalized = formatTimelineTime(state.seqStart); setTimeDraft(normalized); onChange({ seqStartText: normalized }) } }} />
      </span>
    </div>
    <input type="hidden" id="seqStart" value={state.seqStart} readOnly />
  </div>
}
