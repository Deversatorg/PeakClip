import { useI18n } from '../../useI18n'

const PLAY_ICON = 'M3 1.5v11l9-5.5z'
const PAUSE_ICON = 'M3 1.5h3v11H3zM8 1.5h3v11H8z'

/** @typedef {{id: string, title: string, artist: string, position?: number, preview?: string, cover?: string}} MusicTrack */
/** @param {{query?: string, onQueryChange?: (query: string) => void, tracks?: MusicTrack[],
 * pickedId?: string | null, playingId?: string | null, loading?: boolean,
 * error?: 'search' | 'chart' | null, heading?: string,
 * sourceInfo?: {show?: boolean, updatedAt?: number | null, stale?: boolean},
 * showMoreCount?: number, onShowMore?: () => void, onPick?: (id: string) => void,
 * onListen?: (id: string) => void}} props */
export default function MusicCatalog({
  query = '', onQueryChange, tracks = [], pickedId = null, playingId = null,
  loading = false, error = null, heading = '', sourceInfo = {},
  showMoreCount = 0, onShowMore, onPick, onListen,
}) {
  const { t } = useI18n()
  const searchLabel = t('js_music_search', 'Найти трек или исполнителя')
  const isSearchError = error === 'search'
  const message = loading
    ? t('js_music_loading', 'Загружаю чарт…')
    : error
      ? t(isSearchError ? 'js_music_search_error' : 'js_music_error', isSearchError
        ? 'Поиск сейчас недоступен. Попробуйте позже.'
        : 'Чарт сейчас недоступен. Попробуйте позже.')
      : !tracks.length ? t('js_music_nothing', 'Ничего не нашлось. Попробуйте другое название.') : ''
  const showSource = !!sourceInfo.show && !loading && !error
  const updatedAt = sourceInfo.updatedAt
    ? new Date(Number(sourceInfo.updatedAt) * 1000).toLocaleString()
    : ''

  return (
    <>
      <label className="clip__music-search">
        <span className="vh">{searchLabel}</span>
        <input
          type="search" className="clip__music-q" maxLength="100" autoComplete="off"
          placeholder={searchLabel} value={query}
          onChange={event => onQueryChange?.(event.target.value)}
        />
      </label>
      <p className="clip__music-listhead" aria-live="polite">{heading}</p>
      <ol className="clip__music-list" aria-busy={loading ? 'true' : 'false'}>
        {message ? <li className={`clip__music-note${error ? ' is-error' : ''}`}>{message}</li> : tracks.map(track => {
          const id = track.id
          const picked = pickedId === id
          const playing = playingId === id
          const listenLabel = t('js_music_listen', 'Слушать')
          return (
            <li className={`clip__track${picked ? ' is-picked' : ''}${playing ? ' is-playing' : ''}`} data-track-id={id} key={id}>
              <button
                type="button" className="clip__track-play" data-track-id={id}
                aria-label={`${listenLabel}: ${track.artist} — ${track.title}`}
                disabled={!track.preview}
                title={!track.preview ? t('js_music_nopreview', 'без превью') : undefined}
                onClick={() => onListen?.(id)}
              >
                {track.cover
                  ? <img className="clip__track-cover" src={track.cover} alt="" loading="lazy" width="40" height="40" />
                  : <span className="clip__track-cover" />}
                <span className="clip__track-playicon" aria-hidden="true">
                  <svg width="14" height="14" viewBox="0 0 14 14"><path d={playing ? PAUSE_ICON : PLAY_ICON} fill="currentColor" /></svg>
                </span>
              </button>
              <span className="clip__track-pos">{track.position || ''}</span>
              <span className="clip__track-txt">
                <b>{track.title}</b>
                <small>{track.artist}</small>
              </span>
              <button
                type="button" className="clip__ghost clip__track-pick" data-track-id={id}
                aria-pressed={picked}
                onClick={() => onPick?.(id)}
              >{picked ? t('js_music_chosen', 'Выбран') : t('js_music_choose', 'Выбрать')}</button>
            </li>
          )
        })}
        {!message && showMoreCount > 0 && (
          <li className="clip__music-more">
            <button type="button" className="clip__panel-reset clip__music-all" onClick={onShowMore}>
              {t('js_music_more', 'Показать ещё {n}').replace('{n}', String(showMoreCount))}
            </button>
          </li>
        )}
      </ol>
      <p className="clip__music-source">
        {showSource && <>
          {t('js_music_source', 'По данным чарта')}{' '}
          <a href="https://www.deezer.com/" target="_blank" rel="noopener noreferrer">Deezer</a>
          {updatedAt && <> · {updatedAt}</>}
          {sourceInfo.stale && <> · {t('js_music_stale', 'данные могли устареть')}</>}
        </>}
      </p>
    </>
  )
}
