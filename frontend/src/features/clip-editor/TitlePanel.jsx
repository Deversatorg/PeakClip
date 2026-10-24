import { useRef, useState } from 'react'
import { useI18n } from '../../useI18n'

const POSITIONS = ['top', 'center', 'bottom']
/** @type {Array<{ id: string, name: string, values?: { colour?: string } }>} */
const EMPTY_PRESETS = []

export default function TitlePanel({
  domKey,
  values,
  bounds = {},
  durationBounds = { min: 0.5, max: 8 },
  off = false,
  presets = EMPTY_PRESETS,
  onChange,
  onReturn,
  onReset,
  onPresetApply,
  onPresetDelete,
  onPresetSave,
}) {
  const { t } = useI18n()
  const [presetName, setPresetName] = useState('')
  const presetInput = useRef(null)
  const sec = t('js_sec', 'с')
  const knobBounds = (name, fallbackMin, fallbackMax) => ({
    min: bounds[name]?.min ?? fallbackMin,
    max: bounds[name]?.max ?? fallbackMax,
  })
  const size = knobBounds('size', 0.6, 1.8)
  const outline = knobBounds('outline', 0, 16)
  const shadow = knobBounds('shadow', 0, 16)
  const radius = knobBounds('plate_radius', 0, 48)
  const durationMax = durationBounds.max ?? 8
  const durationMin = durationBounds.min ?? 0.5
  const sendKnob = (name, value) => onChange({ kind: 'knob', name, value })
  const shownDuration = Math.min(Number(values.duration), durationMax)
  const durationLabel = `${shownDuration.toFixed(1)} ${sec}`
  const savePreset = () => {
    const name = presetName.trim()
    if (!name) { presetInput.current?.focus(); return }
    onPresetSave(name)
    setPresetName('')
  }

  return (
    <div className={`clip__style${off ? ' is-title-off' : ''}`} data-clip-id={domKey}>
      <div className="clip__title-offnote" role="status" hidden={!off}>
        <span>{t('js_title_off_note', 'Заголовок убран: в видео его не будет. Название клипа останется.')}</span>
        <button type="button" className="clip__ghost" data-title-return onClick={onReturn}>{t('js_title_return', 'Вернуть')}</button>
      </div>
      <div className="clip__panel-head">
        <p className="clip__panel-hint">{t('js_title_shared', 'Одно оформление на все клипы прогона.')}</p>
        <button type="button" className="clip__panel-reset clip__title-reset" onClick={onReset}>{t('js_title_reset', 'Вернуть как в профиле')}</button>
      </div>

      <fieldset className="clip__group" disabled={off}>
        <legend className="clip__group-name">{t('js_group_text', 'Текст')}</legend>
        <div className="clip__grid">
          <label className="clip__knob">
            <span>{t('js_title_colour', 'Цвет текста')}</span>
            <input type="color" data-knob="colour" value={values.colour} onChange={e => sendKnob('colour', e.target.value)} />
          </label>
          <label className="clip__knob">
            <span>{t('js_title_size', 'Кегль')} <b data-out="size">×{Number(values.size).toFixed(2)}</b></span>
            <input type="range" data-knob="size" min={size.min} max={size.max} step="0.05" value={values.size} onChange={e => sendKnob('size', Number(e.target.value))} />
          </label>
          <label className="clip__knob">
            <span>{t('js_title_outline', 'Обводка')} <b data-out="outline">{values.outline}</b></span>
            <input type="range" data-knob="outline" min={outline.min} max={outline.max} step="1" value={values.outline} onChange={e => sendKnob('outline', Number(e.target.value))} />
          </label>
          <label className="clip__knob">
            <span>{t('js_title_shadow', 'Тень')} <b data-out="shadow">{values.shadow}</b></span>
            <input type="range" data-knob="shadow" min={shadow.min} max={shadow.max} step="1" value={values.shadow} onChange={e => sendKnob('shadow', Number(e.target.value))} />
          </label>
        </div>
      </fieldset>

      <fieldset className="clip__group clip__group--plate" disabled={off}>
        <legend className="clip__group-name">{t('js_group_plate', 'Подложка')}</legend>
        <label className="clip__switch">
          <input type="checkbox" className="vh" data-knob="plate" checked={Boolean(values.plate)} onChange={e => sendKnob('plate', e.target.checked)} />
          <i aria-hidden="true" />
          <span>{t('js_title_plate', 'Подложка под текстом')}</span>
        </label>
        <div className="clip__grid clip__plate-knobs">
          <label className="clip__knob">
            <span>{t('js_title_plate_colour', 'Цвет подложки')}</span>
            <input type="color" data-knob="plate_colour" value={values.plate_colour} onChange={e => sendKnob('plate_colour', e.target.value)} />
          </label>
          <label className="clip__knob">
            <span>{t('js_title_plate_alpha', 'Плотность подложки')} <b data-out="plate_alpha">{Math.round(Number(values.plate_alpha) * 100)}%</b></span>
            <input type="range" data-knob="plate_alpha" min="0" max="1" step="0.05" value={values.plate_alpha} onChange={e => sendKnob('plate_alpha', Number(e.target.value))} />
          </label>
          <label className="clip__knob">
            <span>{t('js_title_plate_radius', 'Скругление углов')} <b data-out="plate_radius">{values.plate_radius}</b></span>
            <input type="range" data-knob="plate_radius" min={radius.min} max={radius.max} step="2" value={values.plate_radius} onChange={e => sendKnob('plate_radius', Number(e.target.value))} />
          </label>
        </div>
      </fieldset>

      <fieldset className="clip__group" disabled={off}>
        <legend className="clip__group-name">{t('js_group_show', 'Показ')}</legend>
        <div className="clip__grid">
          <div className="clip__knob">
            <span id={`clipmode-${domKey}`}>{t('js_title_mode', 'Режим заголовка')}</span>
            <div className="clip__seg clip__mode" role="group" aria-labelledby={`clipmode-${domKey}`}>
              <button type="button" data-mode="intro" aria-pressed={values.mode !== 'static'} onClick={() => onChange({ kind: 'mode', value: 'intro' })}>{t('js_title_mode_intro', 'В начале')}</button>
              <button type="button" data-mode="static" aria-pressed={values.mode === 'static'} onClick={() => onChange({ kind: 'mode', value: 'static' })}>{t('js_title_mode_static', 'Постоянный')}</button>
            </div>
          </div>
          <div className="clip__knob">
            <span id={`clippos-${domKey}`}>{t('js_title_position', 'Положение в кадре')}</span>
            <div className="clip__seg clip__pos" role="group" aria-labelledby={`clippos-${domKey}`}>
              {POSITIONS.map(position => <button key={position} type="button" data-pos={position} aria-pressed={values.position === position} onClick={() => onChange({ kind: 'position', value: position })}>{t(`js_title_pos_${position}`, position === 'top' ? 'Сверху' : position === 'bottom' ? 'Снизу' : 'Центр')}</button>)}
            </div>
          </div>
          <label className="clip__knob clip__knob--wide">
            <span>{t('js_title_duration', 'Держится в кадре')} <b data-out="duration">{durationLabel}</b></span>
            <input type="range" data-knob="duration" min={durationMin} max={durationMax} step="0.5" value={values.duration} disabled={values.mode === 'static'} onChange={e => sendKnob('duration', Number(e.target.value))} />
          </label>
        </div>
      </fieldset>

      <fieldset className="clip__group clip__presets" disabled={off}>
        <legend className="clip__group-name">{t('js_title_presets', 'Пресеты оформления')}</legend>
        <div className="clip__preset-list">
          {presets.length ? presets.map(preset => (
            <span className="clip__preset" key={preset.id}>
              <button type="button" className="clip__preset-apply" data-preset={preset.id} title={t('js_title_preset_apply', 'Применить ко всем клипам')} onClick={() => onPresetApply(preset.id)}>
                <i className="clip__style-swatch" style={{ background: preset.values?.colour || '#ffffff' }} aria-hidden="true" />{preset.name}
              </button>
              <button type="button" className="clip__preset-del" data-preset={preset.id} aria-label={`${t('js_title_preset_delete', 'Удалить пресет')} ${preset.name}`} onClick={() => onPresetDelete(preset.id)}>×</button>
            </span>
          )) : <p className="clip__preset-empty">{t('js_title_presets_empty', 'Пока пусто: настройте заголовок и сохраните его под именем.')}</p>}
        </div>
        <div className="clip__preset-save">
          <input type="text" className="clip__preset-name" ref={presetInput} maxLength="40" placeholder={t('js_title_preset_name', 'Название пресета')} aria-label={t('js_title_preset_name', 'Название пресета')} value={presetName} onChange={e => setPresetName(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); savePreset() } }} />
          <button type="button" className="clip__ghost clip__preset-save-btn" onClick={savePreset}>{t('js_title_preset_save', 'Сохранить как пресет')}</button>
        </div>
      </fieldset>
    </div>
  )
}
