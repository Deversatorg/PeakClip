import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { useI18n } from '../../useI18n'
import {
  LANE_MARGIN, clampTo, clockFine, dropUnderPeak, laneAt, loudnessAt,
  musicFragment, slipBase, slipTo, trackDuration, trimTo,
} from '../../shared/media/musicLane'

const PLAY_ICON = 'M3 1.5v11l9-5.5z'
const BAR = 3
const TAP = 4
const pct = part => `${Math.max(0, Math.min(1, part)) * 100}%`
const clock = value => {
  const s = Math.max(0, Math.round(+value || 0))
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60
  return (h ? h + ':' : '') + (h ? String(m).padStart(2, '0') : m) + ':' + String(r).padStart(2, '0')
}

function paintBars(canvas, shape, fragment, left, pps, inset) {
  const width = canvas.clientWidth, height = canvas.clientHeight
  if (!width || !height) return
  const ratio = window.devicePixelRatio || 1
  const w = Math.round(width * ratio), h = Math.round(height * ratio)
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h }
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
  ctx.clearRect(0, 0, width, height)
  const css = getComputedStyle(canvas)
  const on = css.getPropertyValue('--acid').trim() || '#d8ff3e'
  const off = css.getPropertyValue('--paper-700').trim() || '#82807a'
  const step = BAR / pps
  for (let k = Math.max(0, Math.floor(-left / BAR)); k * step < fragment.trackLen; k++) {
    const x = Math.round(left + k * BAR)
    if (x > width) break
    const at = k * step, mid = at + step / 2
    const tall = Math.max(2, loudnessAt(shape, at, Math.min(fragment.trackLen, at + step)) * (height - inset))
    const sounds = mid >= fragment.start && mid <= fragment.start + fragment.length
    ctx.globalAlpha = sounds ? 1 : 0.42
    ctx.fillStyle = sounds ? on : off
    ctx.fillRect(x, (height - tall) / 2, BAR - 1, tall)
  }
  ctx.globalAlpha = 1
}

/** React owns the lane's canvas, controls, pointer gestures and play heads. */
export default function MusicLane({ domKey, picks, lanes, clipLen, peak, onChange, onSolo }) {
  const { t } = useI18n()
  const subscribePick = useCallback(listener => picks.subscribe(domKey, listener), [picks, domKey])
  const readPick = useCallback(() => picks.getSnapshot(domKey), [picks, domKey])
  const pick = useSyncExternalStore(subscribePick, readPick, readPick)
  const subscribeLane = useCallback(listener => lanes.subscribe(domKey, listener), [lanes, domKey])
  const readLane = useCallback(() => lanes.getSnapshot(domKey), [lanes, domKey])
  const view = useSyncExternalStore(subscribeLane, readLane, readLane)
  const laneRef = useRef(null), overRef = useRef(null)
  const ribbonRef = useRef(null), overviewRef = useRef(null)
  const dragRef = useRef(null)
  const [widths, setWidths] = useState({ lane: 0, over: 0 })
  const shape = view.shape?.id === pick?.id ? view.shape : null
  const fragment = useMemo(() => pick
    ? musicFragment(pick, { trackLen: trackDuration(shape, pick), clipLen })
    : null, [pick, shape, clipLen])

  useEffect(() => {
    const lane = laneRef.current, over = overRef.current
    if (!lane || !over) return undefined
    const measure = () => setWidths(previous => {
      const next = { lane: lane.clientWidth, over: over.clientWidth }
      return previous.lane === next.lane && previous.over === next.over ? previous : next
    })
    measure()
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', measure)
      return () => window.removeEventListener('resize', measure)
    }
    const observer = new ResizeObserver(measure)
    observer.observe(lane)
    observer.observe(over)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    if (!fragment) return
    if (widths.lane) {
      const pps = widths.lane * (1 - 2 * LANE_MARGIN) / fragment.clipLen
      paintBars(ribbonRef.current, shape, fragment,
        widths.lane * LANE_MARGIN + (fragment.offset - fragment.start) * pps, pps, 18)
    }
    if (widths.over) paintBars(overviewRef.current, shape, fragment,
      0, widths.over / fragment.trackLen, 8)
  }, [fragment, shape, widths])

  const size = () => ({ trackLen: trackDuration(lanes.getSnapshot(domKey).shape, picks.get(domKey)), clipLen })
  const change = (mutate, commit = true) => {
    const live = picks.get(domKey)
    if (!live || lanes.getSnapshot(domKey).state !== 'ready') return
    mutate(live)
    onChange(live, commit)
  }
  const move = clientX => {
    const d = dragRef.current
    if (!d) return
    if (d.mode !== 'over' && !d.moved && Math.abs(clientX - d.x0) < TAP) return
    d.moved = true
    change(pickValue => {
      const b = d.base
      if (d.mode === 'over') {
        const at = (clientX - d.rect.left) / d.rect.width * b.trackLen
        const start = clampTo(at - d.grab, 0, Math.max(0, b.trackLen - (b.b - b.a)))
        slipTo(pickValue, b, b.a - start)
      } else if (d.mode === 'slip') {
        const pps = d.rect.width * (1 - 2 * LANE_MARGIN) / b.clipLen
        slipTo(pickValue, b, b.p + (clientX - d.x0) / pps)
      } else {
        const inner = d.rect.width * (1 - 2 * LANE_MARGIN)
        const at = (clientX - d.rect.left - d.rect.width * LANE_MARGIN) / inner * b.clipLen
        trimTo(pickValue, b, d.mode === 'trimL' ? 'a' : 'b', at)
      }
    }, false)
  }
  const pointerDown = event => {
    const live = picks.get(domKey)
    if (!live || view.state !== 'ready') return
    event.preventDefault()
    const zone = event.currentTarget
    const rect = zone.getBoundingClientRect()
    const grip = event.target.closest('.clip__music-grip')
    const over = zone.classList.contains('clip__music-over')
    const base = slipBase(live, size())
    const mode = over ? 'over' : grip ? (grip.classList.contains('clip__music-grip--l') ? 'trimL' : 'trimR') : 'slip'
    ;(grip || laneRef.current.querySelector('.clip__music-slip')).focus({ preventScroll: true })
    let grab = 0
    if (over) {
      const start = base.a - base.p, length = base.b - base.a
      const at = (event.clientX - rect.left) / rect.width * base.trackLen
      grab = at >= start && at <= start + length ? at - start : length / 2
    }
    dragRef.current = { zone, rect, mode, base, grab, x0: event.clientX, moved: false }
    zone.classList.add('is-dragging')
    zone.setPointerCapture?.(event.pointerId)
    if (over) move(event.clientX)
  }
  const pointerMove = event => { if (dragRef.current) move(event.clientX) }
  const pointerUp = event => {
    const d = dragRef.current
    if (!d) return
    dragRef.current = null
    d.zone.classList.remove('is-dragging')
    const live = picks.get(domKey)
    if (!live) return
    if (!d.moved) {
      const at = (event.clientX - d.rect.left - d.rect.width * LANE_MARGIN)
        / (d.rect.width * (1 - 2 * LANE_MARGIN)) * d.base.clipLen
      const onTrack = at - d.base.p >= 0 && at - d.base.p <= d.base.trackLen
      if (d.mode !== 'slip' || event.type !== 'pointerup' || peak === null || !onTrack) return
      slipTo(live, d.base, d.base.p + peak - at)
    }
    onChange(live, true)
  }
  const keyDown = event => {
    const grip = event.target.closest('.clip__music-grip')
    const dir = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[event.key]
    const end = { Home: -1, End: 1 }[event.key]
    if (!dir && !end) return
    if (!pick || view.state !== 'ready') return
    event.preventDefault()
    change(live => {
      const base = slipBase(live, size())
      const step = (dir || 0) * (event.altKey ? 0.1 : event.shiftKey ? 5 : 0.5)
      if (grip) {
        const left = grip.classList.contains('clip__music-grip--l')
        trimTo(live, base, left ? 'a' : 'b', end ? end * Infinity : (left ? base.a : base.b) + step)
      } else if (end) slipTo(live, base, end < 0 ? base.a : base.b - base.trackLen)
      else slipTo(live, base, base.p + step)
    })
  }
  const nudge = step => change(live => {
    const base = slipBase(live, size())
    slipTo(live, base, base.p + step)
  })
  const drop = () => change(live => dropUnderPeak(live, {
    shape: lanes.getSnapshot(domKey).shape,
    trackLen: trackDuration(lanes.getSnapshot(domKey).shape, live),
    clipLen,
    peak,
  }))

  const startLabel = fragment ? `${clockFine(fragment.start)}–${clockFine(fragment.start + fragment.length)}` : ''
  const offsetLabel = fragment ? `${clockFine(fragment.offset)}–${clockFine(fragment.offset + fragment.length)}` : ''
  const say = (min, max, now, text) => ({
    'aria-valuemin': min, 'aria-valuemax': Math.round(max * 10) / 10,
    'aria-valuenow': now, 'aria-valuetext': text,
  })
  return (
    <div className={`clip__knob clip__knob--wide clip__music-tl${view.state !== 'ready' ? ' is-loading' : ''}`}>
      <span>{t('js_music_segment', 'Фрагмент трека')}
        <b data-music-out="start">{fragment ? `${startLabel} / ${clock(fragment.trackLen)}` : ''}</b></span>
      <div ref={overRef} className="clip__music-over" aria-hidden="true"
        onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={pointerUp} onPointerCancel={pointerUp}>
        <canvas ref={overviewRef} />
        <i className="clip__music-overwin" style={fragment ? {
          left: pct(fragment.start / fragment.trackLen), width: pct(fragment.length / fragment.trackLen),
        } : undefined} />
        <i className="clip__music-head" hidden={view.trackAt === null}
          style={view.trackAt === null || !fragment ? undefined : { left: pct(view.trackAt / fragment.trackLen) }} />
      </div>
      <span id={`musicclip-${domKey}`}>{t('js_music_in_clip', 'Где звучит в клипе')}
        <b data-music-out="offset">{offsetLabel}</b></span>
      <div ref={laneRef} className="clip__music-lane" role="group" aria-labelledby={`musicclip-${domKey}`}
        data-state={view.state} onPointerDown={pointerDown} onPointerMove={pointerMove}
        onPointerUp={pointerUp} onPointerCancel={pointerUp}>
        <div className="clip__music-slip" role="slider" tabIndex="0"
          aria-label={t('js_music_slip', 'Положение трека под клипом')}
          {...(fragment ? say(0, fragment.trackLen - fragment.length, fragment.start, startLabel) : {})}
          onKeyDown={keyDown}>
          <canvas ref={ribbonRef} className="clip__music-ribbon" aria-hidden="true" />
        </div>
        <i className="clip__music-shade clip__music-shade--l" aria-hidden="true" />
        <i className="clip__music-shade clip__music-shade--r" aria-hidden="true" />
        <i className="clip__music-frame" aria-hidden="true" />
        <div className="clip__music-region" style={fragment ? {
          left: pct(laneAt(fragment.offset, fragment.clipLen)),
          width: pct(laneAt(fragment.offset + fragment.length, fragment.clipLen) - laneAt(fragment.offset, fragment.clipLen)),
        } : undefined}>
          <i className="clip__music-grip clip__music-grip--l" role="slider" tabIndex="0"
            aria-label={t('js_music_in', 'Где музыка вступает')}
            {...(fragment ? say(0, fragment.clipLen, fragment.offset, clockFine(fragment.offset)) : {})}
            onKeyDown={keyDown} />
          <i className="clip__music-grip clip__music-grip--r" role="slider" tabIndex="0"
            aria-label={t('js_music_out', 'Где музыка уходит')}
            {...(fragment ? say(0, fragment.clipLen,
              Math.round((fragment.offset + fragment.length) * 10) / 10,
              clockFine(fragment.offset + fragment.length)) : {})}
            onKeyDown={keyDown} />
        </div>
        <i className="clip__music-peakmark" hidden={peak === null}
          style={peak === null ? undefined : { left: pct(laneAt(peak, clipLen)) }} />
        <i className="clip__music-head" aria-hidden="true" hidden={view.clipAt === null}
          style={view.clipAt === null ? undefined : { left: pct(laneAt(view.clipAt, clipLen)) }} />
      </div>
      <div className="clip__music-tools">
        <button type="button" className="clip__ghost clip__music-drop" hidden={peak === null} onClick={drop}>
          {t('js_music_drop', 'Дроп под пик')}</button>
        <span className="clip__music-nudge">
          <button type="button" className="clip__ghost clip__music-step" data-step="-0.1"
            aria-label={t('js_music_nudge_l', 'Сдвинуть трек на 0,1 с влево')} onClick={() => nudge(-0.1)}>
            <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M9 2.5 4.5 7 9 11.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></svg>
          </button>
          <span aria-hidden="true">{t('js_music_nudge', '0,1 с')}</span>
          <button type="button" className="clip__ghost clip__music-step" data-step="0.1"
            aria-label={t('js_music_nudge_r', 'Сдвинуть трек на 0,1 с вправо')} onClick={() => nudge(0.1)}>
            <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M5 2.5 9.5 7 5 11.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></svg>
          </button>
        </span>
        <button type="button" className={`clip__ghost clip__music-solo${view.solo ? ' is-active' : ''}`}
          aria-pressed={view.solo ? 'true' : 'false'} onClick={onSolo}>
          <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d={PLAY_ICON} fill="currentColor" /></svg>
          <span>{t('js_music_solo', 'Слушать фрагмент')}</span></button>
      </div>
      <p className="clip__music-src" aria-live="polite">{view.text}</p>
      <p className="clip__music-lanehint">{t('js_music_lane_hint',
        'Тяните ленту трека под рамкой клипа: что в рамке, то и звучит. Щелчок по громкому месту ставит его под красную черту пика. Ручки по краям подрезают, где музыка вступает и уходит.')}</p>
    </div>
  )
}
