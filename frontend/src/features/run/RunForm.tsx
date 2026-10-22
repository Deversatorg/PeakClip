import { useCallback, useEffect, useRef, useState } from 'react'
import ClipStage from '../../components/ClipStage'
import { useI18n } from '../../useI18n'
import { useDevMode } from '../../useDevMode'
import { readSourceCredit, writeSourceCredit } from '../../shared/storage/sourceCredit'
import { autoPool, DEFAULT_FORM, reduceForm, usesChatScan, type RunFormState } from './formModel'
import MethodCard from './MethodCard'
import ParamsCard from './ParamsCard'
import SourceCard from './SourceCard'
import { usePlatform } from './usePlatform'

/** Opt-in controlled form. Job actions and status are connected in g4. */
export default function RunForm() {
  const { t } = useI18n()
  const devMode = useDevMode()
  const { platform } = usePlatform()
  const previousPlatform = useRef(platform)
  const [state, setState] = useState<RunFormState>(() => ({ ...DEFAULT_FORM, sourceCredit: readSourceCredit() }))
  const onChange = useCallback((patch: Partial<RunFormState>) => {
    setState(previous => {
      const next = reduceForm(previous, patch)
      if ((patch.url !== undefined && patch.url !== previous.url) ||
        (patch.platform !== undefined && patch.platform !== previous.platform)) next.audioLanguage = undefined
      if (patch.top !== undefined && patch.candidateCount === undefined && !devMode)
        next.candidateCount = autoPool(next, devMode)
      return next
    })
  }, [devMode])
  useEffect(() => writeSourceCredit(state.sourceCredit), [state.sourceCredit])
  useEffect(() => {
    if (previousPlatform.current === platform) return
    previousPlatform.current = platform
    setState(previous => ({ ...reduceForm(previous, { platform }), audioLanguage: undefined }))
  }, [platform])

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
        <div className="panel__head">
          <span className="panel__title">{t('panel_source', 'Источник')}</span>
          <span className="chip">{t('chip_one', 'один запуск за раз')}</span>
        </div>
        <SourceCard state={state} onChange={onChange} />
        {state.platform && <div className="studio__row" id="studioRow">
          <ParamsCard state={state} onChange={onChange} />
          {usesChatScan(state) && <MethodCard state={state} onChange={onChange} />}
        </div>}
        {state.platform && <div className="run-actions" id="runActions">
          <button className="btn" id="startBtn" disabled>{t('btn_start', 'Запустить')}</button>
          <p className="hint">{t('js_start_unavailable', 'Запуск сейчас недоступен. Попробуйте позже.')}</p>
        </div>}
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
