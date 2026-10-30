import { useEffect, useState } from 'react'
import { useI18n } from '../../useI18n'
import type { SourceInfo } from '../../shared/api/sourceInfo'
import type { RunFormState } from './formModel'
import SeqTimeline from './SeqTimeline'
import { useSourceInfo } from './useSourceInfo'

type AudioTrack = { language: string; original?: boolean }
type Props = { state: RunFormState; onChange: (patch: Partial<RunFormState>) => void;
  onInfoChange?: (info: SourceInfo | null) => void }

function tracksOf(info: SourceInfo | null): AudioTrack[] {
  if (!Array.isArray(info?.audio_tracks)) return []
  return info.audio_tracks.filter((track): track is AudioTrack =>
    typeof track === 'object' && track !== null &&
    typeof (track as { language?: unknown }).language === 'string')
}

function languageName(code: string, lang: string) {
  try {
    const name = new Intl.DisplayNames([lang], { type: 'language' }).of(code)
    if (name && name !== code) return name.charAt(0).toLocaleUpperCase(lang) + name.slice(1)
  } catch { /* Unknown language code or older browser. */ }
  return code
}

/** Metadata is requested after a settled, plausible YouTube URL, never on each keystroke. */
export default function YoutubePreview({ state, onChange, onInfoChange }: Props) {
  const { t, lang } = useI18n()
  const url = state.url.trim()
  const validUrl = /(youtube\.com|youtu\.be)/i.test(url)
  const [settledUrl, setSettledUrl] = useState('')
  useEffect(() => {
    if (!validUrl) {
      // oxlint-disable-next-line react/set-state-in-effect
      setSettledUrl('')
      return
    }
    const timer = setTimeout(() => setSettledUrl(url), 600)
    return () => clearTimeout(timer)
  }, [url, validUrl])
  const preview = useSourceInfo(settledUrl)
  const current = validUrl && settledUrl === url
  const info = current ? preview.data : null
  useEffect(() => { onInfoChange?.(info) }, [info, onInfoChange])
  const tracks = tracksOf(info)
  const error = current ? preview.error : null
  const loading = current ? preview.loading : validUrl
  const errorText = error?.kind === 'limited'
    ? t('js_source_rate_limited', 'Источник ограничил запросы. Повторим после паузы.')
    : error?.kind === 'busy'
      ? t('js_source_busy', 'Источник занят. Повторим после паузы.')
      : error?.kind === 'unverified'
        ? error.detail === 'email_not_verified'
          ? t('hint_seq_timeline_unverified', 'Подтвердите адрес электронной почты, чтобы загрузить данные YouTube.')
          : t('js_source_unverified', 'Нужен доступ к этому видео.')
        : error ? t('hint_seq_timeline_error', 'Не удалось получить сведения о видео.') : null

  // Почта не подтверждена: в последовательном режиме это объясняет шкала, без
  // второй такой же строки; после подтверждения предпросмотр повторится сам.
  const emailUnverified = error?.kind === 'unverified' && error.detail === 'email_not_verified'
  const timelineExplains = emailUnverified && state.mode === 'sequential'

  return <div className="youtube-preview">
    {info?.title && <p className="hint" id="sourcePreviewTitle">{info.title}</p>}
    {errorText && !timelineExplains && <p className="subs-warn" id="sourcePreviewError" role="alert">
      {errorText} <button className="btn btn--ghost btn--sm" type="button" onClick={preview.retry}>
        {t('js_source_retry', 'Повторить')}
      </button>
    </p>}
    {tracks.length > 1 && <div className="dubbox" id="dubBox">
      <label htmlFor="audioLanguage">{t('lbl_dub', 'Озвучка')}</label>
      <div className="dubbox__field"><select id="audioLanguage" value={state.audioLanguage || ''}
        onChange={event => onChange({ audioLanguage: event.currentTarget.value || undefined })}>
        {tracks.map((track, index) => <option key={`${track.language}:${index}`} value={track.original ? '' : track.language}>
          {languageName(track.language, lang)} ({t(track.original ? 'dub_original' : 'dub_dubbed', track.original ? 'оригинал' : 'дубляж')})
        </option>)}
      </select></div>
      <p className="hint">{t('hint_dub', 'Звук готовых клипов. Лучшие моменты ищутся по оригиналу.')}</p>
    </div>}
    {state.mode === 'sequential' && <SeqTimeline state={state} sourceInfo={info} loading={loading}
      error={errorText} errorHint={emailUnverified ? errorText : null}
      onChange={onChange} />}
  </div>
}
