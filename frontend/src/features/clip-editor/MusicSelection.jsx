import { useEffect, useRef, useState } from 'react'
import { useI18n } from '../../useI18n'

const percent = value => `${Math.round(Number(value) * 100)}%`
const PLAY_ICON = 'M3 1.5v11l9-5.5z'

export function MusicPickHeader({ pick, onVolumeChange }) {
  const { t } = useI18n()
  if (!pick) return null
  return <>
    <span className="clip__music-pick-label">{t('js_music_pick', 'Для этого клипа')}</span>
    <b className="clip__music-pick-name">{pick.artist} — {pick.title}</b>
    <div className="clip__music-pick-header">
      {[
        ['volume', 'js_music_volume', 'Громкость музыки'],
        ['clipVolume', 'js_music_clip_volume', 'Звук клипа'],
      ].map(([name, key, fallback]) => <label className="clip__knob" key={name}>
        <span>{t(key, fallback)} <b data-music-out={name}>{percent(pick[name])}</b></span>
        <input type="range" data-music={name} min="0" max="1" step="0.05"
          value={pick[name]} onChange={event => onVolumeChange(name, Number(event.target.value))} />
      </label>)}
    </div>
  </>
}

export function MusicPickActions({ pick, burnAllowed = false, trying = false, onTry, onCopy, onBurnChange }) {
  const { t } = useI18n()
  const [copied, setCopied] = useState(false)
  const timer = useRef(null)
  useEffect(() => () => clearTimeout(timer.current), [])
  if (!pick) return null

  const copy = async () => {
    if (!await onCopy()) return
    setCopied(true)
    clearTimeout(timer.current)
    timer.current = setTimeout(() => setCopied(false), 1600)
  }
  const app = t('js_music_app', 'В приложении выставьте так же: добавленный звук {music}, исходный {clip}.')
    .replace('{music}', percent(pick.volume)).replace('{clip}', percent(pick.clipVolume))

  return <>
    <div className="clip__music-pick-actions">
      <button type="button" className={`clip__ghost clip__music-try${trying ? ' is-active' : ''}`}
        aria-pressed={trying} onClick={onTry}>
        <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d={PLAY_ICON} fill="currentColor" /></svg>
        <span>{t('js_music_try', 'Примерить на клипе')}</span>
      </button>
      <a className="clip__ghost clip__music-tiktok" href={pick.tiktok} target="_blank" rel="noopener noreferrer">
        {t('js_music_tiktok', 'Найти в TikTok')}
      </a>
      <button type="button" className="clip__ghost clip__music-copy" onClick={copy}>
        {copied ? t('js_music_copied', 'Скопировано') : t('js_music_copy', 'Скопировать название')}
      </button>
    </div>
    <p className="clip__music-app" data-music-out="app">{app}</p>
    {burnAllowed && <label className="clip__switch clip__music-burn">
      <input type="checkbox" className="vh" data-music-burn checked={pick.burn !== false}
        onChange={event => onBurnChange(event.target.checked)} />
      <i aria-hidden="true" />
      <span>{t('js_music_burn', 'Вшить трек в MP4')}
        <small>{t('js_music_burn_note', 'только для личного просмотра: опубликованный клип площадки заглушат')}</small>
      </span>
    </label>}
  </>
}
