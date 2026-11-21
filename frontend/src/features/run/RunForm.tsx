import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import ClipStage from '../../components/ClipStage'
import { useI18n } from '../../useI18n'
import { useAccount } from '../../useAccount'
import { useDevMode } from '../../useDevMode'
import { readSourceCredit, writeSourceCredit } from '../../shared/storage/sourceCredit'
import { autoPool, DEFAULT_FORM, reduceForm, usesChatScan, type RunFormState } from './formModel'
import MethodCard from './MethodCard'
import ParamsCard from './ParamsCard'
import SourceCard from './SourceCard'
import { usePlatform } from './usePlatform'
import { useRunController } from './useRunController'
import { useHealth } from './useHealth'
import { useRetryRestore } from './useRetryRestore'
import { useEditorHost } from '../clip-editor/editorHost'
import RunActions from './RunActions'
import { StatusPanel } from './StatusPanel'
import { StreamStatus } from './StreamStatus'
import { canStartStream, streamProgress } from './streamModel'
import { PeaksIsland } from './PeaksIsland'
import ClipsCount from '../clips/ClipsCount'
import ClipsVerdict from '../clips/ClipsVerdict'
import ClipDeck from '../clips/ClipDeck'
import BurnAllButton from '../clip-editor/BurnAllButton'
import type { SourceInfo } from '../../shared/api/sourceInfo'

/** Opt-in controlled form. Job actions and status are connected in g4. */
export default function RunForm() {
  const { t } = useI18n()
  const devMode = useDevMode()
  const { platform, setPlatform } = usePlatform()
  const previousPlatform = useRef(platform)
  const { account, ready: accountReady } = useAccount()
  const liveEnabled = canStartStream(useHealth().data?.stream, accountReady ? account?.role : undefined)
  const [draft, setState] = useState<RunFormState>(() => ({ ...DEFAULT_FORM, sourceCredit: readSourceCredit() }))
  const state = useMemo<RunFormState>(() => !liveEnabled && draft.mode === 'stream'
    ? { ...draft, mode: 'highlights' } : draft, [liveEnabled, draft])
  const [youtubeDuration, setYoutubeDuration] = useState<number | null>(null)
  const onSourceInfo = useCallback((info: SourceInfo | null) => setYoutubeDuration(info?.duration ?? null), [])
  const editor = useEditorHost()
  const controller = useRunController(state, youtubeDuration, editor.results, liveEnabled)
  const stateRef = useRef(state)
  useEffect(() => { stateRef.current = state }, [state])
  const applyRetry = useCallback((form: RunFormState) => {
    // The platform effect below would clear the restored dubbing track.
    if (form.platform) previousPlatform.current = form.platform
    if (form.platform) setPlatform(form.platform)
    setYoutubeDuration(null)
    setState(form)
  }, [setPlatform])
  const retryNote = useRetryRestore(controller.run.epoch, () => stateRef.current, devMode, applyRetry)
  const hasJob = Boolean(controller.run.jobId)
  const live = controller.run.jobKind === 'stream'
  const liveJobId = live ? controller.run.jobId : null
  useEffect(() => {
    // The clip/editor island is needed only once a run exists. The results
    // provider keeps resets and snapshots until the lazy renderer binds.
    if (hasJob) void editor.start()
  }, [hasJob, editor])
  const onChange = useCallback((patch: Partial<RunFormState>) => {
    if (patch.url !== undefined || patch.platform !== undefined) setYoutubeDuration(null)
    setState(previous => {
      const visible = !liveEnabled && previous.mode === 'stream' ? { ...previous, mode: 'highlights' as const } : previous
      const next = reduceForm(visible, patch)
      if ((patch.url !== undefined && patch.url !== previous.url) ||
        (patch.platform !== undefined && patch.platform !== previous.platform)) next.audioLanguage = undefined
      if (patch.top !== undefined && patch.candidateCount === undefined && !devMode)
        next.candidateCount = autoPool(next, devMode)
      return next
    })
  }, [devMode, liveEnabled])
  useEffect(() => {
    if (liveJobId && window.location.hash === '#status-section')
      document.getElementById('status-section')?.scrollIntoView?.({ block: 'start' })
  }, [liveJobId])
  const { maxClips, maxHeight } = controller.limits
  useEffect(() => {
    // Потолки тарифа — прямо в полях (quotaForm.js applyLimits): лишние клипы
    // срезаются, качество выше тарифа меняется на лучшее доступное.
    // The plan arrives from the server; the form follows it once per change.
    // oxlint-disable-next-line react/set-state-in-effect
    if (state.top > maxClips) onChange({ top: maxClips })
    // oxlint-disable-next-line react/set-state-in-effect
    if (state.resolution && parseInt(state.resolution, 10) > maxHeight)
      onChange({ resolution: (['1080p', '720p', '480p'] as const).find(value => parseInt(value, 10) <= maxHeight) ?? '' })
  }, [maxClips, maxHeight, state.top, state.resolution, onChange])
  useEffect(() => writeSourceCredit(state.sourceCredit), [state.sourceCredit])
  useEffect(() => {
    if (previousPlatform.current === platform) return
    previousPlatform.current = platform
    setState(previous => ({ ...reduceForm(previous, { platform }), audioLanguage: undefined }))
  }, [platform])

  const launchArchive = () => {
    const archive = streamProgress(controller.run.snapshot).archive
    const params = controller.run.snapshot?.job.params
    if (!liveJobId || !archive || (params?.platform !== 'twitch' && params?.platform !== 'kick')) return
    const form: RunFormState = { ...DEFAULT_FORM, mode: 'highlights', url: archive.url,
      platform: params.platform, method: 'off', cutQuality: 'standard', ignoreStart: 0, ignoreEnd: 0,
      maxDuration: params.max_duration ?? DEFAULT_FORM.maxDuration,
      vertical: params.vertical || 'off', resolution: params.resolution || '1080p',
      burnSubs: params.burn_subs, subtitleStyle: params.subtitle_style,
      sourceStreamJobId: liveJobId,
    }
    applyRetry(form)
    const input = document.getElementById('url')
    input?.focus({ preventScroll: true })
    document.getElementById('run')?.scrollIntoView?.({ block: 'start' })
  }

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
      {controller.healthNote && <div className="banner" id="healthBanner" role="alert">{controller.healthNote}</div>}
      <div className="panel" id="react-run-shell" onKeyDown={event => {
        if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
          event.preventDefault()
          controller.launch()
        }
      }}>
        <div className="panel__head">
          <span className="panel__title">{t('panel_source', 'Источник')}</span>
          <span className="chip">{t('chip_one', 'один запуск за раз')}</span>
        </div>
        <SourceCard state={state} onChange={onChange} onSubmit={controller.launch} onSourceInfo={onSourceInfo} />
        {state.platform && <div className="studio__row" id="studioRow">
          <ParamsCard state={state} onChange={onChange} limits={controller.limits} liveEnabled={liveEnabled} />
          {usesChatScan(state) && <MethodCard state={state} onChange={onChange}
            onStagedModelChange={controller.setStaged} />}
        </div>}
        {state.platform && <RunActions ready={controller.ready} sending={controller.sending}
          platform={state.platform} quotaHint={controller.quotaHint} error={controller.error || controller.healthNote}
          resend={controller.resend} onLaunch={controller.launch} />}
        {retryNote && !controller.run.jobId && !controller.sending && (retryNote.kind === 'ready'
          ? <p className="run-note" id="retryNote" role="status">
            {t('hist_retry_ready', 'Настройки восстановлены. Проверьте их и нажмите «Запустить».')}</p>
          : <p className="run-error" id="retryNote" role="alert">
            {t('hist_retry_unavailable', 'Не удалось восстановить настройки. Откройте историю и попробуйте ещё раз.')}</p>)}
      </div>
      {(controller.run.jobId || controller.sending || controller.watchEvent?.kind === 'gone') &&
        (live ? <StreamStatus key={controller.run.jobId || 'pending'} state={controller.run}
          watchEvent={controller.watchEvent?.kind === 'snapshot' ? null : controller.watchEvent}
          cancelling={controller.cancelling} onCancel={controller.cancel} cancelError={controller.cancelError}
          archiveBusy={controller.sending} onArchive={launchArchive}
        /> : <StatusPanel key={controller.run.jobId || 'pending'} state={controller.run} note={controller.note}
          watchEvent={controller.watchEvent?.kind === 'snapshot' ? null : controller.watchEvent}
          cancelling={controller.cancelling} onCancel={controller.cancel}
          logs={controller.logs} cancelError={controller.cancelError} />)}
      <PeaksIsland />
      <div id="clips-section" className="panel hidden">
        <div className="panel__head clipshead">
          <div className="clipshead__main">
            <h2 className="clipshead__title">{t('panel_clips', 'Готовые клипы')} <ClipsCount /></h2>
            <ClipsVerdict />
          </div>
          <div className="panel__title-group clipshead__acts">
            <BurnAllButton />
          </div>
        </div>
        <div className="clipbar" id="clipManageBar" hidden>
          <button type="button" className="clipbar__add" id="clipAddBtn"
            onClick={e => editor.manage.add(e.currentTarget)}>{t('js_clip_add', '+ Ещё клип')}</button>
          <select className="clipbar__count" id="clipAddCount" aria-label={t('js_clip_add_count', 'Сколько клипов дорезать')}>
            {[1, 2, 3, 5].map(count => <option key={count} value={count}>{count}</option>)}
          </select>
          <button type="button" className="clipbar__pick" id="clipPickBtn" aria-expanded="false" aria-controls="clipMoments"
            onClick={() => editor.manage.toggleMoments()}>
            {t('js_clip_pick', 'Выбрать момент…')}
          </button>
        </div>
        <div className="clipmoments" id="clipMoments" hidden />
        <ClipDeck commands={editor.commands} manage={editor.manage} />
        <ClipStage session={editor.session} commands={editor.commands} manage={editor.manage} controls={editor.stageManage} />
      </div>
      <div id="plot-section" className="panel hidden dev-only">
        <div className="panel__head"><span className="panel__title">{t('panel_plot', 'График вовлечённости')}</span></div>
        <img id="plotImg" alt={t('alt_plot', 'График сигнала зрителей по всей длине записи')} />
      </div>
    </div>
  </section>
}
