import { useI18n } from '../../useI18n'

const percent = value => `${Math.round(Number(value) * 100)}%`
const clock = value => {
  if (typeof value === 'string' && value.includes(':')) return value
  const seconds = Math.max(0, Math.round(Number(value) || 0))
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  const remainder = seconds % 60
  return `${hours ? `${hours}:` : ''}${hours ? String(minutes).padStart(2, '0') : minutes}:${String(remainder).padStart(2, '0')}`
}

const controls = [
  ['share', 'js_foot_share', 'Доля кадра', 0.3, 0.6, 0.01],
  ['scale', 'js_foot_scale', 'Масштаб вставки', 0.5, 2, 0.05],
  ['focus', 'js_foot_focus', 'Кадр клипа', 0, 1, 0.01],
  ['start', 'js_foot_start', 'Начало вставки', 0, 59, 0.5],
  ['volume', 'js_foot_volume', 'Звук вставки', 0, 1, 0.05],
]

export default function FootageSelection({ pick, status = /** @type {{text?: string, kind?: string} | null} */ (null), onPosition, onValue, onRemove }) {
  const { t } = useI18n()
  const isImage = pick?.media_type === 'image'
  const duration = Number(pick?.duration) || 60
  const startMax = Math.max(0, Math.floor(duration - 1))
  const focusLabel = !pick ? '' : pick.focus <= 0.02 ? t('js_foot_focus_top', 'верх')
    : pick.focus >= 0.98 ? t('js_foot_focus_low', 'низ')
      : Math.abs(pick.focus - 0.5) <= 0.02 ? t('js_foot_focus_mid', 'центр') : percent(pick.focus)
  const output = name => {
    if (!pick) return ''
    if (name === 'share') return percent(pick.share)
    if (name === 'scale') return percent(Number(pick.scale) || 1)
    if (name === 'focus') return focusLabel
    if (name === 'start') return isImage ? '—' : clock(pick.start)
    return pick.hasAudio === false || isImage ? t('js_foot_noaudio', 'нет звука')
      : pick.volume > 0 ? percent(pick.volume) : t('js_foot_muted', 'выкл')
  }

  return <div className="clip__foot-pick" hidden={!pick}>
    <div className="clip__foot-pick-head">
      <img className="clip__foot-pick-thumb" alt="" width="54" height="72"
        src={pick ? `/api/footage/${encodeURIComponent(pick.id)}/thumb` : undefined} />
      <div className="clip__foot-pick-title">
        <span className="clip__foot-pick-label">{t('js_foot_pick', 'Вставка для этого клипа')}</span>
        <b className="clip__foot-pick-name">{pick?.title ?? ''}</b>
        <div className="clip__foot-pos" role="group" aria-label={t('js_foot_position', 'Расположение')}>
          {['bottom', 'top'].map(position => <button type="button" key={position}
            className={`clip__foot-posbtn${pick?.position === position ? ' is-active' : ''}`}
            data-position={position} aria-pressed={pick?.position === position ? 'true' : 'false'}
            onClick={() => onPosition(position)}>
            <i className={`clip__foot-posglyph clip__foot-posglyph--${position}`} aria-hidden="true" />
            {position === 'top' ? t('js_foot_top', 'Сверху') : t('js_foot_bottom', 'Снизу')}
          </button>)}
        </div>
      </div>
    </div>
    <div className="clip__grid clip__foot-set">
      {controls.map(([name, labelKey, fallback, min, max, step]) => <label className="clip__knob" key={name}>
        <span>{t(labelKey, fallback)} <b data-foot-out={name}>{output(name)}</b></span>
        <input type="range" data-foot={name} min={min} max={name === 'start' ? startMax : max} step={step}
          disabled={name === 'start' ? isImage : name === 'volume' ? pick?.hasAudio === false || isImage : false}
          value={pick?.[name] ?? min}
          onChange={event => onValue(name, Number(event.target.value))} />
      </label>)}
    </div>
    <div className="clip__foot-pick-actions">
      <button type="button" className="clip__ghost clip__foot-remove" onClick={onRemove}>
        {t('js_foot_remove', 'Убрать вставку')}</button>
      <p className={`clip__foot-status${status?.kind ? ` is-${status.kind}` : ''}`} aria-live="polite">{status?.text ?? ''}</p>
    </div>
    <p className="clip__foot-subnote">{t('js_foot_nosubs', 'В предпросмотре кадр собран из чистого видео, без субтитров: при прожиге они лягут поверх готового кадра.')}</p>
  </div>
}
