import { useI18n } from '../../useI18n'

/** The peak chart still belongs to legacy.js until the clip/editor migration.
 * React provides stable empty nodes and never writes inside its chart layers. */
export function PeaksIsland() {
  const { t } = useI18n()
  return <div className="reveal" id="statusReveal">
    <button type="button" className="reveal__tab hidden" id="tabPeaks"
      aria-expanded="false" aria-controls="panePeaks">
      <span className="reveal__tab-name">{t('summary_peaks', 'График вовлечённости')}</span>
      <span className="reveal__tab-count" id="momentsCount" aria-hidden="true" />
    </button>
    <div className="reveal__pane hidden" id="panePeaks" role="region" aria-labelledby="tabPeaks">
      <div className="peakchart" id="momentsRail">
        <div className="peakchart__head">
          <div className="peakchart__intro">
            <p className="peakchart__title" id="momentsTitle" />
            <p className="peakchart__lede" id="momentsLede" />
          </div>
          <ul className="peakchart__legend">
            <li><i className="peakchart__key peakchart__key--curve" aria-hidden="true" /><span id="momentsKeyCurve" /></li>
            <li><i className="peakchart__key peakchart__key--clip" aria-hidden="true" /><span>{t('peaks_key_clip', 'Отрезок клипа')}</span></li>
            <li><i className="peakchart__key peakchart__key--typical" aria-hidden="true" /><span>{t('peaks_key_typical', 'Обычный уровень')}</span></li>
          </ul>
        </div>
        <div className="peakchart__frame" id="momentsFrame">
          <div className="peakchart__spot" id="momentsSpot" aria-hidden="true" />
          <svg className="peakchart__svg" viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true" focusable="false">
            <defs>
              <linearGradient id="peakFill" x1="0" y1="0" x2="0" y2="1"><stop className="peakchart__stop-a" offset="0%" /><stop className="peakchart__stop-b" offset="100%" /></linearGradient>
              <linearGradient id="peakFillClip" x1="0" y1="0" x2="0" y2="1"><stop className="peakchart__stop-clip-a" offset="0%" /><stop className="peakchart__stop-clip-b" offset="100%" /></linearGradient>
            </defs>
            <g id="momentsPlot" />
          </svg>
          <div className="peakchart__pins" id="momentsTrack" />
          <div className="peakchart__cursor" id="momentsCursor" hidden aria-hidden="true">
            <span className="peakchart__tag"><span className="peakchart__tag-time" id="momentsCursorTime" /><span className="peakchart__tag-level" id="momentsCursorLevel" /></span>
          </div>
        </div>
        <div className="peakchart__axis" id="momentsAxis" aria-hidden="true" />
        <div className="peakchart__detail">
          <div className="peakchart__nav">
            <button type="button" className="peakchart__step" id="momentsPrev" data-step="-1" aria-label={t('peaks_prev', 'Предыдущий момент')}>‹</button>
            <button type="button" className="peakchart__step" id="momentsNext" data-step="1" aria-label={t('peaks_next', 'Следующий момент')}>›</button>
          </div>
          <output className="peakchart__readout" id="momentsReadout" aria-live="polite" />
          <button type="button" className="peakchart__open" id="momentsOpen" hidden>{t('peaks_open', 'Открыть клип')}</button>
        </div>
      </div>
    </div>
  </div>
}
