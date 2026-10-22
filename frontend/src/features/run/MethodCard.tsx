import { useEffect, useState } from 'react'
import { fetchModelStatus } from '../../shared/api/modelStatus'
import { useDevMode } from '../../useDevMode'
import { useI18n } from '../../useI18n'
import { devHeaders } from '../../quotaForm'
import { autoPool, isMl, methodAvailable, rerankerValue, type Method, type RunFormState } from './formModel'
import { useHealth } from './useHealth'

type StagedModel = { available: boolean; allowed: boolean; reason: string }

interface MethodCardProps {
  state: RunFormState
  onChange: (patch: Partial<RunFormState>) => void
  onStagedModelChange?: (model: StagedModel | null) => void
}

const methods: { value: Method; name: string; hint: string; fallback: string; detail: string; dev?: boolean }[] = [
  { value: 'off', name: 'mopt_chat_name', hint: 'mopt_chat_hint', fallback: 'По реакции чата',
    detail: 'Берём моменты, где чат взорвался сильнее всего.' },
  { value: 'local_ml_only', name: 'mopt_ml_name', hint: 'mopt_ml_hint', fallback: 'Умный отбор',
    detail: 'Модель пересматривает всплески чата и оставляет самые смотрибельные.' },
  { value: 'ollama', name: 'mopt_ai_name', hint: 'mopt_ai_hint', fallback: 'AI-редактор',
    detail: 'Самый медленный вариант отбора.', dev: true },
  { value: 'heuristic', name: 'mopt_formula_name', hint: 'mopt_formula_hint', fallback: 'Проверочная формула',
    detail: 'Служебный способ проверки переранжирования.', dev: true },
]

const depths = [
  { value: 'fast', key: 'dopt_fast_name', hint: 'dopt_fast_hint', label: 'Быстро', detail: 'Результат раньше.' },
  { value: 'standard', key: 'dopt_std_name', hint: 'dopt_std_hint', label: 'Стандарт', detail: 'Баланс времени и выбора.' },
  { value: 'max', key: 'dopt_max_name', hint: 'dopt_max_hint', label: 'Максимум', detail: 'Самый тщательный анализ.' },
] as const

/** Controlled selection of the chat or model reranker. Server availability is advisory;
 * buildJobBody and the server still enforce the choice at submission. */
export default function MethodCard({ state, onChange, onStagedModelChange }: MethodCardProps) {
  const { t } = useI18n()
  const devMode = useDevMode()
  const health = useHealth()
  const ml = health.data?.local_ml as { available?: boolean; reason?: string } | undefined
  const localMlOk = ml ? ml.available === true : null
  const [accountRevision, setAccountRevision] = useState(0)
  const [staged, setStaged] = useState<StagedModel | null>(null)
  const selectedIsMl = isMl(rerankerValue(state, devMode))
  const stagedOk = !!(staged?.available && staged.allowed)

  useEffect(() => {
    const onAccount = () => {
      setStaged(null)
      onStagedModelChange?.(null)
      setAccountRevision(value => value + 1)
    }
    window.addEventListener('peakclip:account', onAccount)
    return () => window.removeEventListener('peakclip:account', onAccount)
  }, [onStagedModelChange])

  useEffect(() => {
    let current = true
    if (!devMode) {
      // oxlint-disable-next-line react/set-state-in-effect
      setStaged(null)
      onStagedModelChange?.(null)
      return () => { current = false }
    }
    void fetchModelStatus('staged_v3', devHeaders() as Record<string, string>).then(answer => {
      if (!current) return
      const next = { available: answer.available === true, allowed: answer.allowed === true,
        reason: typeof answer.reason === 'string' ? answer.reason : '' }
      setStaged(next)
      onStagedModelChange?.(next)
    }, () => {
      if (!current) return
      const next = { available: false, allowed: false, reason: '' }
      setStaged(next)
      onStagedModelChange?.(next)
    })
    return () => { current = false }
  }, [devMode, accountRevision, onStagedModelChange])

  useEffect(() => {
    if (!methodAvailable(state.method, devMode, localMlOk)) onChange({ method: 'off', dualCut: false, mlModel: 'active', candidateCount: Math.max(20, state.top) })
    else if (state.mlModel === 'staged_v3' && !stagedOk) onChange({ mlModel: 'active' })
  }, [state.method, state.mlModel, state.top, devMode, localMlOk, stagedOk, onChange])

  const changeMethod = (method: Method) => {
    const candidateCount = autoPool({ ...state, method, dualCut: method === 'local_ml_only' ? state.dualCut : false }, devMode)
    onChange({ method, dualCut: method === 'local_ml_only' && state.dualCut,
      mlModel: method === 'local_ml_only' ? state.mlModel : 'active', candidateCount })
  }

  return <fieldset className="gcard sketchy" id="methodCard">
    <legend className="vh">{t('hdr_method', 'Как отбирать моменты')}</legend>
    <div className="mcard__head">
      <h3 className="gcard__t" aria-hidden="true">{t('hdr_method', 'Как отбирать моменты')}</h3>
      <p className="hint">{t('hint_method', 'Метод решает, какие из найденных всплесков станут клипами.')}</p>
    </div>
    <div className="mlist" id="methodList">
      {methods.filter(option => !option.dev || devMode).map(option => {
        const unavailable = !methodAvailable(option.value, devMode, localMlOk)
        return <label className={`mopt${unavailable ? ' is-unavailable' : ''}`} key={option.value}
          id={option.value === 'local_ml_only' ? 'methodMl' : undefined}>
          <input type="radio" name="method" value={option.value} className="vh"
            checked={state.method === option.value} disabled={unavailable}
            onChange={() => changeMethod(option.value)} />
          <span className="mopt__box sketchy">
            <span className="mopt__dot" aria-hidden="true" />
            <span className="mopt__name">{t(option.name, option.fallback)}</span>
            <span className="mopt__hint">{t(option.hint, option.detail)}</span>
            {option.value === 'local_ml_only' && unavailable &&
              <span className="mopt__why" id="methodMlWhy">{t('mopt_ml_why', 'Модель сейчас недоступна.')}{ml?.reason ? ` ${ml.reason}` : ''}</span>}
          </span>
        </label>
      })}
    </div>
    {selectedIsMl && <div className="depth" id="depthBox">
      <div className="depth__head">
        <p className="gcard__label" id="depthLabel">{t('depth_label', 'Тщательность умного отбора')}</p>
        <p className="hint">{t('depth_hint', 'Чем тщательнее отбор, тем дольше анализ.')}</p>
      </div>
      <div className="depth__opts" role="radiogroup" aria-labelledby="depthLabel">
        {depths.map(depth => <label className="dopt" key={depth.value}>
          <input type="radio" name="mlDepth" value={depth.value} className="vh"
            checked={state.mlDepth === depth.value}
            onChange={() => onChange({ mlDepth: depth.value,
              candidateCount: autoPool({ ...state, mlDepth: depth.value }, devMode) })} />
          <span className="dopt__box sketchy"><span className="dopt__name">{t(depth.key, depth.label)}</span>
            <span className="dopt__hint">{t(depth.hint, depth.detail)}</span></span>
        </label>)}
      </div>
    </div>}
    {devMode && <div className="devzone" id="devZone">
      <span className="devzone__tag">DEV · сравнение и отладка</span>
      <label className={`tgl${state.method !== 'local_ml_only' ? ' is-idle' : ''}`} id="dualCutTgl">
        <input type="checkbox" id="dualCut" className="vh" checked={state.dualCut}
          disabled={state.method !== 'local_ml_only'}
          onChange={event => onChange({ dualCut: event.target.checked })} />
        <span className="tgl__sw" aria-hidden="true" />
        <span className="tgl__txt">{t('dual_cut_title', 'Нарезать двумя способами')}</span>
      </label>
      <div className="devzone__pool">
        <label className="gcard__label" htmlFor="candidateCount">{t('lbl_candidate_count', 'Пул кандидатов')}</label>
        <input type="number" id="candidateCount" value={state.candidateCount} min="5" max="200"
          onChange={event => onChange({ candidateCount: Number(event.target.value) })} />
      </div>
      <div className={`devzone__model${!selectedIsMl ? ' is-idle' : ''}`} id="mlModelBox">
        <p className="gcard__label" id="mlModelLabel">{t('lbl_ml_model', 'Модель умного отбора')}</p>
        <div className="mtrack" role="radiogroup" aria-labelledby="mlModelLabel">
          <label className="mtrack__opt"><input type="radio" name="mlModel" value="active" className="vh"
            checked={state.mlModel === 'active'} disabled={!selectedIsMl}
            onChange={() => onChange({ mlModel: 'active' })} />
            <span className="mtrack__box">{t('opt_ml_model_active', 'Действующая')}</span></label>
          <label className="mtrack__opt"><input type="radio" name="mlModel" value="staged_v3" className="vh"
            checked={state.mlModel === 'staged_v3'} disabled={!selectedIsMl || !stagedOk}
            onChange={() => onChange({ mlModel: 'staged_v3' })} />
            <span className="mtrack__box">{t('opt_ml_model_v3', 'Graded v3 · эксперимент')}</span></label>
        </div>
        {staged && !stagedOk && <p className="hint mtrack__why" id="mlModelWhy" role="status">
          {staged.available ? t('ml_model_v3_denied', 'Graded v3 недоступна этому аккаунту.')
            : t('ml_model_v3_missing', 'Graded v3 нет в этой установке.')}
          {staged.reason ? ` ${staged.reason}` : ''}
        </p>}
      </div>
    </div>}
  </fieldset>
}
