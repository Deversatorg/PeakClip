import { useState } from 'react'
import { usesChatScan, type RunFormState } from './formModel'
import { useI18n } from '../../useI18n'

type Props = { state: RunFormState; onChange: (patch: Partial<RunFormState>) => void }

const PRESETS: Record<string, Partial<RunFormState>> = {
  best: { top: 1, maxDuration: 45, ignoreStart: 300, ignoreEnd: 0, delay: 15, vertical: 'blur', cutQuality: 'deep' },
  shorts: { top: 3, maxDuration: 45, ignoreStart: 300, ignoreEnd: 0, delay: 15, vertical: 'blur', cutQuality: 'deep' },
  classic: { top: 5, maxDuration: 90, ignoreStart: 300, ignoreEnd: 0, delay: 15, vertical: 'off', cutQuality: 'deep' },
  quick: { top: 10, maxDuration: 60, ignoreStart: 300, ignoreEnd: 0, delay: 15, vertical: 'blur', cutQuality: 'deep' },
}

const PRESET_LABELS = [
  ['best', 'preset_best_n', 'Лучший момент', 'preset_best_m', '1 шт · 45 с · 9:16'],
  ['shorts', 'preset_1_n', 'Шортсы', 'preset_1_m', '3 шт · 45 с · 9:16'],
  ['classic', 'preset_2_n', 'Хайлайты', 'preset_2_m', '5 шт · 90 с · 16:9'],
  ['quick', 'preset_3_n', 'Максимум', 'preset_3_m', '10 шт · 60 с · 9:16'],
] as const

export default function ParamsCard({ state, onChange }: Props) {
  const { t } = useI18n()
  const [revealed, setRevealed] = useState(false)
  const [presetExpanded, setPresetExpanded] = useState(false)
  const scan = usesChatScan(state)
  const chosen = (key: 'resolution' | 'cutQuality' | 'vertical') => Boolean(state[key])
  const matchesPreset = (preset: Partial<RunFormState>) => Object.entries(preset)
    .every(([key, value]) => state[key as keyof RunFormState] === value)
  const revealLooks = () => setRevealed(true)
  const selectLook = (key: 'resolution' | 'cutQuality' | 'vertical', value: string) => {
    onChange({ [key]: value })
    revealLooks()
  }

  function numberField(id: keyof RunFormState, labelKey: string, fallback: string,
    min: number, max: number, step: number, value: number, className = '') {
    return <div className={'gcard__row ' + className} key={id}>
      <label className="gcard__label" htmlFor={id}>{t(labelKey, fallback)}</label>
      <input id={id} type="number" value={Number.isFinite(value) ? value : ''} min={min} max={max} step={step}
        onChange={event => onChange({ [id]: event.currentTarget.value === '' ? 0 : Number(event.currentTarget.value) })} />
    </div>
  }

  return <div className="run-params">
    <div>
      <h3 className="gcard__t">{t('hdr_presets', 'С чего начать')}</h3>
      <div className="presets" id="presets">
        {PRESET_LABELS.map(([id, nameKey, name, metaKey, meta]) => <button key={id} type="button"
          className={'preset sketchy' + (matchesPreset(PRESETS[id]!) ? ' is-on' : '')} data-preset={id}
          aria-pressed={matchesPreset(PRESETS[id]!)}
          onClick={() => { onChange(PRESETS[id]!); revealLooks(); setPresetExpanded(true) }}>
          <span className="preset__name">{t(nameKey, name)}</span>
          <span className="preset__meta">{t(metaKey, meta)}</span>
        </button>)}
      </div>
    </div>

    <fieldset className="gcard sketchy" id="paramsCard">
      <legend className="vh">{t('hdr_what', 'Сколько и какой длины')}</legend>
      <h3 className="gcard__t">{t('hdr_what', 'Сколько и какой длины')}</h3>
      <div className="params">
        {numberField('top', 'lbl_clips', 'Клипов за прогон', 1, 20, 1, state.top)}
        {numberField('maxDuration', 'lbl_max_dur', 'Максимум на клип', 5, 180, 5, state.maxDuration)}
        {scan && <>
          <div className="gcard__row">
            {numberField('ignoreStart', 'lbl_ign_start', 'Пропустить с начала, сек', 0, 7200, 30, state.ignoreStart)}
            {numberField('ignoreEnd', 'lbl_ign_end', 'И с конца, сек', 0, 7200, 30, state.ignoreEnd)}
          </div>
          <label className="gcard__label" htmlFor="delay">{t('lbl_delay', 'Задержка чата')}</label>
          <input id="delay" type="range" min={0} max={60} step={1} value={state.delay}
            onChange={event => onChange({ delay: Number(event.currentTarget.value) })} />
        </>}
      </div>
      {state.platform === 'youtube' && state.mode === 'sequential' && <label className="tgl seqtl__dyntgl" id="dynTgl">
        <input id="dynamicDuration" type="checkbox" className="vh" checked={state.dynamicDuration}
          onChange={event => onChange({ dynamicDuration: event.currentTarget.checked })} />
        <span className="tgl__sw" aria-hidden="true" />
        <span className="tgl__txt">{t('tgl_dyndur_n', 'Динамическая обрезка')}</span>
      </label>}
    </fieldset>

    <fieldset className="gcard sketchy" id="looksCard">
      <legend className="vh">{t('hdr_looks', 'Как это будет выглядеть')}</legend>
      <h3 className="gcard__t">{t('hdr_looks', 'Как это будет выглядеть')}</h3>
      <p className="gcard__label" id="resLabel">{t('lbl_resolution', 'Качество видео')}</p>
      <div className="segs" id="resOpts" role="radiogroup" aria-labelledby="resLabel">
        {(['480p', '720p', '1080p'] as const).map((value, i) => <label className={`seg seg--${['fast', 'rec', 'pro'][i]}`} key={value}>
          <input type="radio" name="resolution" value={value} className="vh" checked={state.resolution === value}
            onChange={() => selectLook('resolution', value)} />
          <span className="seg__box sketchy"><span className="seg__name">{value}</span>
            <span className="seg__meta">{t(['badge_res_480', 'badge_res_720', 'badge_res_1080'][i], ['Быстро', 'Оптимально', 'Исходник'][i])}</span>
            <span className="seg__more"><span className="seg__more-in"><span className="seg__more-txt">
              {t(['hint_res_480', 'hint_res_720', 'hint_res_1080'][i], ['Быстрый рендер и небольшой файл.', 'Оптимально для вертикальных площадок.', 'Исходное качество записи.'][i])}
            </span></span></span>
          </span>
        </label>)}
      </div>

      {scan && <div id="qualityGroup" className={presetExpanded || revealed && chosen('resolution') ? '' : 'hidden'}>
        <p className="gcard__label" id="qualityLabel">{t('lbl_cut_quality', 'Точность нарезки')}</p>
        <div className="segs" id="qualityOpts" role="radiogroup" aria-labelledby="qualityLabel">
          {(['standard', 'deep'] as const).map(value => <label className="seg seg--hinted" key={value}>
            <input type="radio" name="cutQuality" value={value} className="vh" checked={state.cutQuality === value}
              onChange={() => selectLook('cutQuality', value)} />
            <span className="seg__box sketchy"><span className="seg__name">{t(value === 'deep' ? 'opt_qdeep_n' : 'opt_qstd_n', value === 'deep' ? 'Высокая' : 'Обычная')}</span>
              <span className="seg__meta">{t(value === 'deep' ? 'opt_qdeep_h' : 'opt_qstd_h', value === 'deep' ? 'Дополнительный проход анализа.' : 'Быстрый анализ.')}</span></span>
          </label>)}
        </div>
      </div>}

      <div id="formatGroup" className={presetExpanded || revealed && chosen('resolution') && (!scan || chosen('cutQuality')) ? '' : 'hidden'}>
        <p className="gcard__label" id="vertLabel">{t('lbl_format', 'Формат видео')}</p>
        <div className="opts" id="vertOpts" role="radiogroup" aria-labelledby="vertLabel">
          {(['off', 'blur', 'crop', 'auto'] as const).map((value, i) => <label className="opt" key={value}>
            <input type="radio" name="vertical" value={value} className="vh" checked={state.vertical === value}
              onChange={() => selectLook('vertical', value)} />
            <span className="opt__box sketchy"><span className="opt__name">{t(['opt_raw_n', 'opt_blur_n', 'opt_crop_n', 'opt_auto_n'][i], ['Как есть', 'Размытые поля', 'Обрезка по центру', 'Автоматически'][i])}</span>
              <span className="opt__hint">{t(['opt_raw_h', 'opt_blur_h', 'opt_crop_h', 'opt_auto_h'][i], ['16:9 — исходный кадр.', '9:16 — фон дорисован блюром.', '9:16 — края кадра обрезаны.', '9:16 — кадрирование по содержимому.'][i])}</span></span>
          </label>)}
        </div>
      </div>
      <label className="tgl" id="sourceCreditTgl">
        <input type="checkbox" id="sourceCredit" className="vh" checked={state.sourceCredit}
          onChange={event => onChange({ sourceCredit: event.currentTarget.checked })} />
        <span className="tgl__sw" aria-hidden="true" />
        <span className="tgl__txt">{t('tgl_credit_n', 'Указать автора')}<small id="sourceCreditHint">{t('tgl_credit_h', 'Добавить автора источника к клипу')}</small></span>
      </label>
    </fieldset>
  </div>
}
