import { useCallback, useSyncExternalStore } from 'react'
import { useI18n } from '../../useI18n'
import { clipFileLinksStore } from './clipFileLinksStore'

const RANK_SRC = { chat: 'Чат', ml: 'ML' }

/**
 * @param {{domKey: string, rank: number, source?: string | null, eventTime: string,
 *   durationSeconds: number, subtitleLines?: number, hero?: boolean,
 *   twin?: {source: string, rank: number} | null, missedVertical?: boolean,
 *   subtitleWarning?: string | null, subtitleError?: string | null,
 *   titleValue?: string, candidateId?: string, runId?: string, styleId?: string,
 *   onTitleInput?: import('react').FormEventHandler<HTMLInputElement>,
 *   onTitleKeyDown?: import('react').KeyboardEventHandler<HTMLInputElement>}} props
 */
export default function ClipHeader({
  domKey, rank, source = null, eventTime, durationSeconds, subtitleLines = 0,
  hero = false, twin = null, missedVertical = false, subtitleWarning, subtitleError,
  titleValue = '', candidateId = '', runId = '', styleId = '', onTitleInput, onTitleKeyDown,
}) {
  const { t } = useI18n()
  const subscribe = useCallback(listener => clipFileLinksStore.subscribe(domKey, listener), [domKey])
  const snapshot = useCallback(() => clipFileLinksStore.getSnapshot(domKey), [domKey])
  const links = useSyncExternalStore(subscribe, snapshot, snapshot)
  const sourceLabel = source ? t(`js_rank_src_${source}`, RANK_SRC[source]) : ''
  const rankLabel = sourceLabel
    ? `${sourceLabel}, ${t('js_rank', 'Место')} ${rank}`
    : `${t('js_rank', 'Место')} ${rank}`

  return <header className="clip__head">
    <div className="clip__meta">
      <span className="clip__rank" aria-label={rankLabel}>#{rank}</span>
      {sourceLabel && <span className="clip__rank-src" aria-hidden="true">{sourceLabel}</span>}
      <span className="clip__facts">
        <span>{eventTime} <b>{t('js_timecode', 'в исходнике')}</b></span>
        <span>{durationSeconds} {t('js_sec', 'с')}</span>
        {subtitleLines > 0 && <span>{subtitleLines} {t('js_lines', 'строк')}</span>}
      </span>
    </div>
    {(hero || twin || missedVertical || subtitleWarning || subtitleError) && <div className="clip__tags">
      {hero && <span className="clip__tag clip__crown">{t('js_top_moment', 'Сильнейший сигнал зрителей')}</span>}
      {twin && <span className="clip__tag clip__twin">
        {t(`js_also_in_${twin.source}`, twin.source === 'ml' ? 'Также в топе ML' : 'Также в топе чата')} · #{twin.rank}
      </span>}
      {missedVertical && <span className="clip__tag clip__warn">{t('js_vert_failed', '9:16 не вышло')}</span>}
      {subtitleWarning
        ? <span className="clip__tag clip__warn" title={subtitleWarning}>{subtitleWarning}</span>
        : subtitleError && <span className="clip__tag clip__warn" title={subtitleError}>{t('js_subs_error', 'Ошибка субтитров')}</span>}
    </div>}
    <label className="clip__title-label" htmlFor={`cliptitle-${domKey}`}>
      {t('js_title_label', 'Название')}
    </label>
    <input type="text" id={`cliptitle-${domKey}`} className="clip__title-input"
      defaultValue={titleValue}
      placeholder={t('js_edit_title_ph', 'Название клипа...')}
      data-clip-id={domKey}
      data-candidate-id={candidateId}
      data-run-id={runId}
      data-url={links.wideUrl}
      data-orig-url={links.originalUrl || links.wideUrl}
      data-vurl={links.verticalUrl}
      data-sub={links.subtitleUrl}
      data-style={styleId}
      onInput={onTitleInput}
      onKeyDown={onTitleKeyDown} />
  </header>
}
