import { useEffect, useRef } from 'react'
import { useI18n } from '../../useI18n'

const PLAY_ICON = 'M3 1.5v11l9-5.5z'

/** Waveform and fragment controls for the selected music track. */
export default function MusicLane({
  domKey,
  onPointerDown,
  onPointerMove,
  onPointerUp,
  onKeyDown,
  onStep,
  onDrop,
  onSolo,
  onResize,
}) {
  const { t } = useI18n()
  const rootRef = useRef(null)

  useEffect(() => {
    const root = rootRef.current
    if (!root || !onResize) return undefined

    const resize = () => onResize(root.getBoundingClientRect())
    resize()
    if (typeof ResizeObserver !== 'undefined') {
      const observer = new ResizeObserver(resize)
      observer.observe(root)
      return () => observer.disconnect()
    }
    window.addEventListener('resize', resize)
    return () => window.removeEventListener('resize', resize)
  }, [onResize])

  return (
    <div ref={rootRef} className="clip__knob clip__knob--wide clip__music-tl is-loading">
      <span>{t('js_music_segment', 'Фрагмент трека')}
        <b data-music-out="start" /></span>
      <div className="clip__music-over" aria-hidden="true"
        onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}>
        <canvas />
        <i className="clip__music-overwin" />
        <i className="clip__music-head" hidden />
      </div>
      <span id={`musicclip-${domKey}`}>{t('js_music_in_clip', 'Где звучит в клипе')}
        <b data-music-out="offset" /></span>
      <div className="clip__music-lane" role="group" aria-labelledby={`musicclip-${domKey}`}
        data-state="loading" onPointerDown={onPointerDown} onPointerMove={onPointerMove}
        onPointerUp={onPointerUp} onPointerCancel={onPointerUp}>
        <div className="clip__music-slip" role="slider" tabIndex="0"
          aria-label={t('js_music_slip', 'Положение трека под клипом')}
          onKeyDown={onKeyDown}>
          <canvas className="clip__music-ribbon" aria-hidden="true" />
        </div>
        <i className="clip__music-shade clip__music-shade--l" aria-hidden="true" />
        <i className="clip__music-shade clip__music-shade--r" aria-hidden="true" />
        <i className="clip__music-frame" aria-hidden="true" />
        <div className="clip__music-region">
          <i className="clip__music-grip clip__music-grip--l" role="slider" tabIndex="0"
            aria-label={t('js_music_in', 'Где музыка вступает')} onKeyDown={onKeyDown} />
          <i className="clip__music-grip clip__music-grip--r" role="slider" tabIndex="0"
            aria-label={t('js_music_out', 'Где музыка уходит')} onKeyDown={onKeyDown} />
        </div>
        <i className="clip__music-peakmark" aria-hidden="true" />
        <i className="clip__music-head" aria-hidden="true" hidden />
      </div>
      <div className="clip__music-tools">
        <button type="button" className="clip__ghost clip__music-drop" onClick={onDrop}>
          {t('js_music_drop', 'Дроп под пик')}</button>
        <span className="clip__music-nudge">
          <button type="button" className="clip__ghost clip__music-step" data-step="-0.1"
            aria-label={t('js_music_nudge_l', 'Сдвинуть трек на 0,1 с влево')}
            onClick={event => onStep?.(-0.1, event)}>
            <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M9 2.5 4.5 7 9 11.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></svg>
          </button>
          <span aria-hidden="true">{t('js_music_nudge', '0,1 с')}</span>
          <button type="button" className="clip__ghost clip__music-step" data-step="0.1"
            aria-label={t('js_music_nudge_r', 'Сдвинуть трек на 0,1 с вправо')}
            onClick={event => onStep?.(0.1, event)}>
            <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M5 2.5 9.5 7 5 11.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></svg>
          </button>
        </span>
        <button type="button" className="clip__ghost clip__music-solo" onClick={onSolo}>
          <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d={PLAY_ICON} fill="currentColor" /></svg>
          <span>{t('js_music_solo', 'Слушать фрагмент')}</span></button>
      </div>
      <p className="clip__music-src" aria-live="polite" />
      <p className="clip__music-lanehint">{t('js_music_lane_hint',
        'Тяните ленту трека под рамкой клипа: что в рамке, то и звучит. Щелчок по громкому месту ставит его под красную черту пика. Ручки по краям подрезают, где музыка вступает и уходит.')}</p>
    </div>
  )
}
