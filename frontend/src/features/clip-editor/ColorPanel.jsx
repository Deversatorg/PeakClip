import { useI18n } from '../../useI18n'

const CONTROLS = [
  { name: 'brightness', key: 'js_color_brightness', label: 'Яркость', step: '0.02' },
  { name: 'contrast', key: 'js_color_contrast', label: 'Контраст', step: '0.05' },
  { name: 'saturation', key: 'js_color_saturation', label: 'Насыщенность', step: '0.05' },
  { name: 'gamma', key: 'js_color_gamma', label: 'Гамма / средние тона', step: '0.05' },
]

const signed = value => {
  const number = Number(value) || 0
  return `${number > 0 ? '+' : ''}${number.toFixed(2)}`
}

export default function ColorPanel({ domKey, values, bounds = {}, onChange, onReset }) {
  const { t } = useI18n()

  return (
    <div className="clip__style clip__color" data-clip-id={domKey}>
      <div className="clip__panel-head">
        <p className="clip__panel-hint">{t('js_color_hint', 'Своя настройка у каждого клипа. В файл попадает вместе с заголовком.')}</p>
        <button type="button" className="clip__panel-reset clip__color-reset" onClick={onReset}>
          {t('js_color_reset', 'Сбросить цветокор')}
        </button>
      </div>
      <div className="clip__grid">
        {CONTROLS.map(({ name, key, label, step }) => {
          const value = values?.[name] ?? 0
          const range = bounds?.[name] || {}
          const output = name === 'brightness' ? signed(value) : `×${Number(value).toFixed(2)}`
          return (
            <label className="clip__knob" key={name}>
              <span>{t(key, label)} <b data-color-out={name}>{output}</b></span>
              <input
                type="range" data-grade={name}
                min={range.min ?? (name === 'brightness' ? -0.5 : name === 'saturation' ? 0 : 0.5)}
                max={range.max ?? (name === 'brightness' ? 0.5 : name === 'saturation' ? 3 : 2)}
                step={step} value={value}
                onChange={event => onChange(name, Number(event.target.value))}
              />
            </label>
          )
        })}
      </div>
    </div>
  )
}
