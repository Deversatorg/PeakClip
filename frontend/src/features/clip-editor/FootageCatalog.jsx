import { useEffect, useRef, useState } from 'react'
import { useI18n } from '../../useI18n'

/* Наведение на обложку — короткий немой отрывок ролика вместо кадра: что
   внутри, видно без выбора. Отрывок сервер делает один раз
   (/api/footage/{id}/teaser), до его готовности остаётся обложка. Задержка —
   чтобы проход курсора через сетку не запускал десяток загрузок. */
const TEASER_DELAY_MS = 150

const reduceMotion = () => typeof window !== 'undefined' && !!window.matchMedia
  && window.matchMedia('(prefers-reduced-motion: reduce)').matches

/** @param {{id: string}} props */
function FootageTeaser({ id }) {
  const ref = useRef(/** @type {HTMLVideoElement | null} */ (null))
  const [on, setOn] = useState(false)
  useEffect(() => {
    const video = ref.current
    if (!video) return undefined
    video.play().catch(() => {})
    return () => {
      // Release the download and the decoder, not only the node.
      video.pause()
      video.removeAttribute('src')
      video.load()
    }
  }, [])
  return <video ref={ref} className={`clip__foot-teaser${on ? ' is-on' : ''}`} muted loop playsInline
    aria-hidden="true" src={`/api/footage/${encodeURIComponent(id)}/teaser`} onPlaying={() => setOn(true)} />
}

const CATEGORIES = [
  ['all', 'js_foot_cat_all', 'Все'],
  ['games', 'js_foot_cat_games', 'Игры'],
  ['asmr', 'js_foot_cat_asmr', 'Мыло и песок'],
  ['press', 'js_foot_cat_press', 'Пресс'],
  ['challenge', 'js_foot_cat_challenge', 'Челленджи'],
  ['other', 'js_foot_cat_other', 'Другое'],
  ['own', 'js_foot_cat_own', 'Своё'],
]

/** @typedef {{items?: Array<{id: string, title: string, category?: string, kind?: string}>, category?: string,
 * pickedId?: string | null, loading?: boolean, error?: boolean,
 * onCategory?: (category: string) => void, onShowOwn?: () => void,
 * onPick?: (id: string) => void, onDelete?: (id: string) => Promise<boolean>}} FootageCatalogProps */
/** @param {FootageCatalogProps} props */
export function FootageCategoryChips({ category = 'all', items = [], onCategory }) {
  const { t } = useI18n()
  const present = new Set(items.map(item => item.category))
  const categories = CATEGORIES.filter(([id]) => id === 'all' || id === 'own' || present.has(id))
  return <div className="clip__foot-chips" role="group" aria-label={t('js_foot_cats', 'Раздел библиотеки')}>
    {categories.map(([id, key, fallback]) => <button type="button" key={id}
      className={`clip__foot-chip${category === id ? ' is-active' : ''}`}
      data-cat={id} aria-pressed={category === id}
      onClick={() => onCategory?.(id)}>{t(key, fallback)}</button>)}
  </div>
}

/** @param {FootageCatalogProps} props */
export function FootageGrid({
  items = [], category = 'all', pickedId = null, loading = false, error = false,
  onShowOwn, onPick, onDelete,
}) {
  const { t } = useI18n()
  const [armedId, setArmedId] = useState(null)
  const [deletingId, setDeletingId] = useState(null)
  const [teaserId, setTeaserId] = useState(/** @type {string | null} */ (null))
  const teaserTimer = useRef(0)

  useEffect(() => () => window.clearTimeout(teaserTimer.current), [])

  function wantTeaser(id) {
    window.clearTimeout(teaserTimer.current)
    if (reduceMotion()) return
    teaserTimer.current = window.setTimeout(() => setTeaserId(id), TEASER_DELAY_MS)
  }

  function dropTeaser(id) {
    window.clearTimeout(teaserTimer.current)
    setTeaserId(current => (current === id ? null : current))
  }

  useEffect(() => {
    if (!armedId) return undefined
    const timer = window.setTimeout(() => setArmedId(null), 4000)
    return () => window.clearTimeout(timer)
  }, [armedId])

  const shown = items.filter(item => category === 'all' || item.category === category)
  const showPlus = category === 'all'
  const message = loading
    ? t('js_foot_loading', 'Загружаю библиотеку…')
    : error
      ? t('js_foot_error', 'Библиотека сейчас недоступна. Попробуйте позже.')
      : !shown.length && !showPlus ? t('js_foot_empty', 'Здесь пока пусто. Добавьте своё видео.') : ''

  async function handleDelete(id) {
    if (deletingId) return
    if (armedId !== id) {
      setArmedId(id)
      return
    }
    setArmedId(null)
    setDeletingId(id)
    try {
      await onDelete?.(id)
    } catch {
      // The parent owns the visible error status; the button becomes usable again.
    } finally {
      setDeletingId(null)
    }
  }

  return <>
    <ul className="clip__foot-grid" aria-busy={loading ? 'true' : 'false'}>
      {message ? <li className={`clip__foot-note${error ? ' is-error' : ''}`} role={error ? 'alert' : undefined}>{message}</li> : <>
        {shown.map(item => {
          const picked = pickedId === item.id
          const own = item.kind === 'own'
          const armed = armedId === item.id
          const deleting = deletingId === item.id
          const remove = t('js_foot_delete', 'Удалить')
          return <li className={`clip__foot-tile${picked ? ' is-picked' : ''}`} data-foot-id={item.id} key={item.id}>
            <button type="button" className="clip__foot-tilebtn" data-foot-id={item.id}
              aria-pressed={picked} onClick={() => onPick?.(item.id)}
              onPointerEnter={event => { if (event.pointerType === 'mouse') wantTeaser(item.id) }}
              onPointerLeave={event => { if (event.pointerType === 'mouse') dropTeaser(item.id) }}
              onFocus={() => wantTeaser(item.id)} onBlur={() => dropTeaser(item.id)}>
              <span className="clip__foot-tilemedia"><img src={`/api/footage/${encodeURIComponent(item.id)}/thumb`} alt="" loading="lazy" />
                {teaserId === item.id && <FootageTeaser id={item.id} />}</span>
              <span className="clip__foot-tilename">{item.title}</span>
            </button>
            {own && <button type="button" className={`clip__foot-del${armed ? ' is-armed' : ''}`}
              data-foot-id={item.id} aria-label={`${armed ? t('js_foot_delete_sure', 'Точно удалить?') : remove}: ${item.title}`}
              disabled={deleting || !!deletingId} onClick={() => handleDelete(item.id)}>
              {deleting || armed ? t('js_foot_delete_sure', 'Точно удалить?') : remove}
            </button>}
          </li>
        })}
        {showPlus && <li className="clip__foot-tile">
          <button type="button" className="clip__foot-tilebtn clip__foot-plus" onClick={onShowOwn}>
            <span className="clip__foot-plusmark" aria-hidden="true">+</span>
            <span className="clip__foot-tilename">{t('js_foot_plus', 'Своё видео или фото')}</span>
          </button>
        </li>}
      </>}
    </ul>
  </>
}

/** @param {FootageCatalogProps} props */
export default function FootageCatalog(props) {
  return <>
    <FootageCategoryChips items={props.items} category={props.category} onCategory={props.onCategory} />
    <FootageGrid {...props} />
  </>
}
