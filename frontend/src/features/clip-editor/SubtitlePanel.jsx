import { SUB_FONT, SUB_POSITIONS, SUB_STYLE_IDS, SUB_STYLE_LABEL_KEYS } from './subtitleModel'
import { useI18n } from '../../useI18n'

export default function SubtitlePanel({ state, note = '', onChange }) {
  const { t } = useI18n()

  return (
    <div className={`clip__style clip__subs${state.enabled ? '' : ' is-off'}`}>
      <div className="clip__panel-head">
        <p className="clip__panel-hint">{t('js_subs_hint', 'Видны поверх клипа сразу. В файл ложатся по «Вшить в MP4» вместе с заголовком.')}</p>
      </div>
      <button
        type="button"
        className="clip__subs-on"
        aria-pressed={state.enabled}
        onClick={() => onChange({ kind: 'toggle' })}
      >
        <span className="clip__subs-switch" aria-hidden="true" />
        <span>{t('js_subs_toggle', 'Субтитры в кадре')}</span>
      </button>
      <fieldset className="clip__group clip__subs-group" disabled={!state.enabled}>
        <legend className="clip__group-name">{t('js_subs_style', 'Стиль')}</legend>
        <div className="clip__subs-styles">
          {SUB_STYLE_IDS.map(style => (
            <button
              key={style}
              type="button"
              className={`clip__subs-style clip__subs-style--${style}`}
              data-sub-style={style}
              aria-pressed={state.style === style}
              onClick={() => onChange({ kind: 'style', value: style })}
            >
              <span className="clip__subs-sample" style={{ fontFamily: SUB_FONT[style] }} aria-hidden="true">Ab</span>
              <span className="clip__subs-name">{t(SUB_STYLE_LABEL_KEYS[style], style)}</span>
            </button>
          ))}
        </div>
      </fieldset>
      <fieldset className="clip__group clip__subs-group" disabled={!state.enabled}>
        <legend className="clip__group-name">{t('js_subs_position', 'Положение')}</legend>
        <div className="clip__subs-positions">
          {SUB_POSITIONS.map(([id, labelKey, label]) => (
            <button
              key={id}
              type="button"
              className="clip__subs-pos"
              data-sub-pos={id}
              aria-pressed={state.position === id}
              onClick={() => onChange({ kind: 'position', value: id })}
            >
              {t(labelKey, label)}
            </button>
          ))}
        </div>
      </fieldset>
      <p className="clip__subs-note" hidden={!note}>{note}</p>
    </div>
  )
}
