import { useRef, useState } from 'react'
import { useI18n } from '../../useI18n'

const MODES = ['auto', 'smart', 'asd', 'blur', 'layout', 'manual']
const DEFAULT_CROP = { x: 0.3418, y: 0, width: 0.3164, height: 1 }
const clamp = (value, min, max) => Math.max(min, Math.min(max, value))

export default function FramePanel({
  domKey, mode, crop = DEFAULT_CROP, locked = true, cleanWideUrl = '', status = { text: '', kind: '' }, busy = false,
  badge = '',
  onModeChange, onCropChange, onLockChange, onCenter, onRerender,
}) {
  const { t } = useI18n()
  const [scrub, setScrub] = useState(0)
  const [time, setTime] = useState('00:00')
  const videoRef = useRef(null)
  const dragRef = useRef(null)
  const modeLabels = {
    auto: t('js_framing_mode_auto', 'Автоматически'),
    smart: t('js_framing_mode_smart', 'Следить за действием'),
    asd: t('js_framing_mode_asd', 'По говорящему'),
    blur: t('js_framing_mode_blur', 'Полный кадр с размытием'),
    layout: t('js_framing_mode_layout', 'Вебка + экран'),
    manual: t('js_framing_mode_manual', 'Ручная рамка'),
  }

  const beginDrag = (event) => {
    const target = event.target
    const handle = target.closest?.('.clip__crop-handle')
    const box = target.closest?.('.clip__crop-box')
    if (!handle && !box) return
    const container = (handle || box).closest('.clip__crop-container')
    const rect = container?.getBoundingClientRect()
    if (!rect?.width || !rect?.height) return
    event.preventDefault()
    try { target.setPointerCapture?.(event.pointerId) } catch { /* capture may be unavailable */ }
    dragRef.current = {
      pointerId: event.pointerId, startX: event.clientX, startY: event.clientY,
      rectW: rect.width, rectH: rect.height, init: { ...crop }, handle: handle?.dataset.handle || null,
    }
  }

  const moveDrag = (event) => {
    const drag = dragRef.current
    if (!drag || event.pointerId !== drag.pointerId) return
    event.preventDefault()
    const dx = (event.clientX - drag.startX) / drag.rectW
    const dy = (event.clientY - drag.startY) / drag.rectH
    const init = drag.init
    let { x, y, width, height } = init
    const normRatio = (9 / 16) / (drag.rectW / drag.rectH)
    if (!drag.handle) {
      x = clamp(init.x + dx, 0, 1 - width)
      y = clamp(init.y + dy, 0, 1 - height)
    } else {
      const h = drag.handle
      if (h.includes('e')) width = clamp(init.width + dx, 0.05, 1 - init.x)
      if (h.includes('s')) height = clamp(init.height + dy, 0.05, 1 - init.y)
      if (h.includes('w')) {
        const nextWidth = clamp(init.width - dx, 0.05, init.x + init.width)
        x = init.x + init.width - nextWidth
        width = nextWidth
      }
      if (h.includes('n')) {
        const nextHeight = clamp(init.height - dy, 0.05, init.y + init.height)
        y = init.y + init.height - nextHeight
        height = nextHeight
      }
      if (locked) {
        if (h === 'w' || h === 'e') {
          height = Math.min(1 - y, width / normRatio)
          width = height * normRatio
        } else {
          width = Math.min(1 - x, height * normRatio)
          height = width / normRatio
        }
      }
    }
    width = clamp(width, 0.05, 1)
    height = clamp(height, 0.05, 1)
    x = clamp(x, 0, 1 - width)
    y = clamp(y, 0, 1 - height)
    onCropChange({ x, y, width, height })
  }

  const seek = (value) => {
    const next = Number(value)
    setScrub(next)
    const video = videoRef.current
    if (video?.duration) {
      const seconds = next / 100 * video.duration
      video.currentTime = seconds
      setTime(`${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`)
    }
  }

  const boxStyle = {
    left: `${(crop.x * 100).toFixed(2)}%`, top: `${(crop.y * 100).toFixed(2)}%`,
    width: `${(crop.width * 100).toFixed(2)}%`, height: `${(crop.height * 100).toFixed(2)}%`,
  }
  const handles = ['nw', 'ne', 'sw', 'se', 'n', 's', 'w', 'e']

  return (
    <div
      className="clip__style clip__framing" data-clip-id={domKey}
      onPointerDown={beginDrag}
      onPointerMove={moveDrag}
      onPointerUp={event => { if (dragRef.current?.pointerId === event.pointerId) dragRef.current = null }}
      onPointerCancel={() => { dragRef.current = null }}
    >
      <div className="clip__panel-head">
        <p className="clip__panel-hint">{t('js_framing_hint', 'Как вертикальная версия кадрирует исходник. Меняется после перерендера.')}</p>
        <span className="clip__framing-current-badge dev-only" data-framing-badge="1">{badge || mode}</span>
      </div>
      <div className="clip__framing-body">
        <div className="clip__framing-modes" role="group" aria-label={t('js_framing_title', 'Кадрирование 9:16')}>
          {MODES.map(key => <button
            key={key} type="button" className={`clip__framing-mode-btn${key === mode ? ' is-active' : ''}`}
            aria-pressed={key === mode} data-mode={key} data-clip-id={domKey} onClick={() => onModeChange(key)}
          ><span className="clip__framing-mode-name">{modeLabels[key]}</span><span className="clip__framing-mode-code dev-only" aria-hidden="true">{key}</span></button>)}
        </div>
        <div className={`clip__crop-editor${mode === 'manual' ? '' : ' hidden'}`} data-clip-id={domKey}>
          <div className="clip__crop-editor-header">
            <span className="clip__crop-hint">{t('js_crop_hint', 'Перетащите рамку и потяните за углы, чтобы выбрать область.')}</span>
            <div className="clip__crop-tools">
              <button type="button" className={`clip__ghost clip__crop-lock${locked ? ' is-active' : ''}`} aria-pressed={locked} data-clip-id={domKey} onClick={() => onLockChange(!locked)}>
                {locked ? t('js_crop_lock_on', 'Пропорция 9:16') : t('js_crop_lock_off', 'Свободная рамка')}
              </button>
              <button type="button" className="clip__ghost clip__crop-center" data-clip-id={domKey} onClick={onCenter}>{t('js_crop_center', 'По центру 9:16')}</button>
            </div>
          </div>
          <div className="clip__crop-container" data-clip-id={domKey}>
            <video ref={videoRef} className="clip__crop-source" src={cleanWideUrl ? `${cleanWideUrl}#t=0.1` : undefined} preload="metadata" muted playsInline />
            <div className="clip__crop-box" style={boxStyle}>
              <div className="clip__crop-grid" />
              {handles.map(handle => <div key={handle} className={`clip__crop-handle clip__crop-handle--${handle}`} data-handle={handle} />)}
              <span className="clip__crop-badge">{locked ? '9:16' : `${(crop.width * 16 / (crop.height * 9)).toFixed(2)}`}</span>
            </div>
          </div>
          <div className="clip__crop-scrub-row">
            <span className="clip__crop-scrub-label">{t('js_crop_frame', 'Кадр')}</span>
            <input aria-label={t('js_crop_frame', 'Кадр')} type="range" className="clip__crop-scrub" data-clip-id={domKey} min="0" max="100" step="0.1" value={scrub} onChange={event => seek(event.target.value)} />
            <span className="clip__crop-time" data-clip-id={domKey}>{time}</span>
            <span className="clip__crop-coords dev-only" data-clip-id={domKey}>X: {(crop.x * 100).toFixed(0)}% Y: {(crop.y * 100).toFixed(0)}% W: {(crop.width * 100).toFixed(0)}% H: {(crop.height * 100).toFixed(0)}%</span>
          </div>
        </div>
        <div className="clip__framing-actions">
          <button type="button" className="clip__ghost btn--rerender-framing" data-clip-id={domKey} disabled={busy} onClick={onRerender}>
            {t(busy ? 'js_framing_rerendering' : 'js_framing_rerender_btn', busy ? 'Кадрирую…' : 'Перерендерить клип')}
          </button>
          <div className={`clip__framing-status${status?.kind ? ` is-${status.kind}` : ''}`} aria-live="polite">{status?.text || ''}</div>
        </div>
      </div>
    </div>
  )
}
