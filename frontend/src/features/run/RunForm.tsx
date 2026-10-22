import ClipStage from '../../components/ClipStage'
import { useI18n } from '../../useI18n'

/** The opt-in React shell; form controls arrive in g3, run flow in g4. */
export default function RunForm() {
  const { t } = useI18n()
  return <section className="section section--line" id="run" aria-labelledby="run-title">
    <div className="shell">
      <div className="section__head">
        <div className="section__num">03</div>
        <div><span className="eyebrow eyebrow--data">Run it</span>
          <h2 className="section__title" id="run-title">
            {t('run_title', 'Запустить на своей записи: стрим или видео')}
          </h2></div>
      </div>
      <div id="banner" className="banner hidden" role="alert" />
      <div className="panel" id="react-run-shell">
        <p>{t('js_start_unavailable', 'Запуск сейчас недоступен. Попробуйте позже.')}</p>
      </div>
      <div id="panePeaks" className="hidden" />
      <div id="clips-section" className="panel hidden">
        <div id="clipDeck" />
        <ClipStage />
      </div>
      <div id="plot-section" className="panel hidden dev-only" />
    </div>
  </section>
}
