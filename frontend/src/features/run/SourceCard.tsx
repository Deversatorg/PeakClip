import type { KeyboardEvent, ReactNode } from 'react'
import { usePlatform } from './usePlatform'
import type { Platform } from './platformStore'
import { supportsStream, type RunFormState } from './formModel'
import { useI18n } from '../../useI18n'
import YoutubePreview from './YoutubePreview'
import type { SourceInfo } from '../../shared/api/sourceInfo'

type Props = {
  state: RunFormState
  onChange: (patch: Partial<RunFormState>) => void
  onSubmit?: () => void
  onSourceInfo?: (info: SourceInfo | null) => void
}

const platformChoices: { value: Platform; key: string; label: string; hintKey: string; hint: string }[] = [
  { value: 'twitch', key: 'opt_twitch', label: 'Twitch', hintKey: 'opt_twitch_desc', hint: 'Запись стрима · момент по всплеску чата' },
  { value: 'kick', key: 'opt_kick', label: 'Kick', hintKey: 'opt_kick_desc', hint: 'Завершённая запись · момент по всплеску чата' },
  { value: 'youtube', key: 'opt_youtube', label: 'YouTube', hintKey: 'opt_youtube_desc', hint: 'Любое видео · момент по пикам перемоток' },
]

function Choice({ checked, children, hint, name, value, onChange }: {
  checked: boolean; children: ReactNode; hint: string; name: string; value: string
  onChange: () => void
}) {
  return <label className="opt">
    <input type="radio" name={name} value={value} className="vh" checked={checked} onChange={onChange} />
    <span className="opt__box sketchy"><span className="opt__name">{children}</span>
      <span className="opt__hint">{hint}</span></span>
  </label>
}

/** Mode is displayed inside the parameter card, but shares controlled form state. */
export function ModeSelector({ state, onChange, liveEnabled = false }: Pick<Props, 'state' | 'onChange'> & { liveEnabled?: boolean }) {
  const { t } = useI18n()
  const platform = state.platform
  if (!platform || platform === 'kick' && !liveEnabled) return null
  return <div id="modeContainer" className="mode-selector">
    <h3 className="gcard__t">{t('hdr_mode', 'Режим нарезки')}</h3>
    <div className="opts">
      <Choice name="mode" value="highlights" checked={state.mode === 'highlights'}
        onChange={() => onChange({ mode: 'highlights' })} hint={t('opt_highlights_desc', 'Лучшие моменты')}>
        {t('opt_highlights', 'Пики')}
      </Choice>
      {liveEnabled && supportsStream(platform) && <Choice name="mode" value="stream" checked={state.mode === 'stream'}
        onChange={() => onChange({ mode: 'stream' })} hint={t('stream_mode_hint', 'Моменты по ходу эфира')}>
        {t('stream_mode', 'Лайв')}
      </Choice>}
      {platform === 'youtube' && <Choice name="mode" value="sequential" checked={state.mode === 'sequential'}
        onChange={() => onChange({ mode: 'sequential' })} hint={t('opt_sequential_desc', 'С таймкода частями')}>
        {t('opt_sequential', 'Подряд')}
      </Choice>}
      {platform === 'twitch' && <label className="opt" id="optModeClip">
        <input type="radio" name="mode" value="clip" className="vh" checked={state.mode === 'clip'}
          onChange={() => onChange({ mode: 'clip' })} />
        <span className="opt__box sketchy"><span className="opt__name">{t('opt_clip', 'Готовый клип')}</span>
          <span className="opt__hint">{t('opt_clip_desc', 'Один Twitch Clip по ссылке')}</span></span>
      </label>}
    </div>
  </div>
}

export default function SourceCard({ state, onChange, onSubmit, onSourceInfo }: Props) {
  const { t } = useI18n()
  const { setPlatform } = usePlatform()
  const platform = state.platform
  const clip = platform === 'twitch' && state.mode === 'clip'
  const urlCopy = state.mode === 'stream'
    ? { label: 'stream_url_label', hint: 'stream_url_hint', cue: platform === 'kick' ? 'stream_url_kick' : 'stream_url_twitch',
      title: 'Ссылка на канал', help: 'Вставьте ссылку на канал, который сейчас в эфире.',
      example: platform === 'kick' ? 'https://kick.com/channel' : 'https://www.twitch.tv/channel' }
    : platform === 'youtube'
    ? { label: 'lbl_url_youtube', hint: 'hint_url_youtube', cue: 'plc_url_youtube',
      title: 'Ссылка на YouTube', help: 'Вставь ссылку на YouTube-видео.', example: 'https://www.youtube.com/watch?v=...' }
    : platform === 'kick'
      ? { label: 'lbl_url', hint: 'hint_url_kick', cue: 'plc_url_kick',
        title: 'Ссылка на запись', help: 'Нужна ссылка на завершённую запись Kick.', example: 'https://kick.com/channel/videos/00000000-0000-0000-0000-000000000000' }
      : clip
        ? { label: 'lbl_url_clip', hint: 'hint_url_clip', cue: 'plc_url_clip',
          title: 'Ссылка на клип', help: 'Вставь ссылку на готовый Twitch Clip.', example: 'https://www.twitch.tv/channel/clip/...' }
        : { label: 'lbl_url', hint: 'hint_url', cue: 'plc_url',
          title: 'Ссылка на запись', help: 'Нужен адрес записи стрима, а не канала: twitch.tv/videos/12345. Enter запускает сразу, с параметрами ниже.',
          example: 'https://www.twitch.tv/videos/...' }
  const changePlatform = (value: Platform) => {
    setPlatform(value)
    onChange({ platform: value })
  }
  const submitOnEnter = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter' && onSubmit) {
      event.preventDefault()
      onSubmit()
    }
  }

  return <div className={`studio${platform ? '' : ' no-platform'}`} id="studio">
    <fieldset className="gcard sketchy" style={{ marginBottom: '24px' }}>
      <legend className="vh">{t('hdr_platform', 'Платформа')}</legend>
      <h3 className="gcard__t" aria-hidden="true">{t('hdr_platform', 'Платформа')}</h3>
      <div className="opts">
        {platformChoices.map(choice => <Choice key={choice.value} name="platform" value={choice.value}
          checked={platform === choice.value} onChange={() => changePlatform(choice.value)}
          hint={t(choice.hintKey, choice.hint)}>
          <span>{t(choice.key, choice.label)}</span>
        </Choice>)}
      </div>
    </fieldset>

    {!platform && <p className="platform-gate-hint" id="platformGateHint">
      {t('hint_pick_platform', 'Выбери платформу выше, чтобы настроить нарезку.')}
    </p>}

    <div className="urlbox">
      <label htmlFor="url">{t(urlCopy.label, urlCopy.title)}</label>
      <div className="urlbox__cue" aria-hidden="true">
        <span id="urlCue">{t(urlCopy.cue, urlCopy.example)}</span>
        <svg width="46" height="32" viewBox="0 0 46 32" fill="none" aria-hidden="true">
          <path d="M4 4c15 0 27 8 33 21" stroke="#ff5fc4" strokeWidth="2.5" strokeLinecap="round" />
          <path d="M28 22l10 4 1-10" stroke="#ff5fc4" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </div>
      <div className="urlbox__field" id="urlField">
        <input type="url" id="url" value={state.url} placeholder={t(urlCopy.cue, urlCopy.example)}
          onChange={event => onChange({ url: event.currentTarget.value })} onKeyDown={submitOnEnter} />
      </div>
      <p className="hint">{t(urlCopy.hint, urlCopy.help)}</p>
    </div>

    {platform === 'youtube' && <YoutubePreview state={state} onChange={onChange} onInfoChange={onSourceInfo} />}
  </div>
}
