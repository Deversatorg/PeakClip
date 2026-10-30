import { useI18n } from '../../useI18n'
import ResendVerification from '../../components/auth/ResendVerification'

const ignoreResendState = () => {}

export interface RunActionsProps {
  ready: boolean
  sending: boolean
  platform?: 'twitch' | 'kick' | 'youtube' | ''
  quotaHint?: string | null
  error?: string | null
  resend?: boolean
  onLaunch: () => void
}

/** Button state comes from health, quota, account and watch state in the parent.
 * An invalid form is reported on click so its exact field can receive focus. */
export default function RunActions({ ready, sending, platform, quotaHint, error, resend, onLaunch }: RunActionsProps) {
  const { t } = useI18n()
  return <div className="run-actions" id="runActions">
    <button type="button" className="btn" id="startBtn" disabled={!ready || sending} onClick={onLaunch}>
      {sending ? t('js_run_starting', 'Запускаю…') : platform === 'youtube'
        ? t('btn_start_youtube', 'Нарезать видео') : t('btn_start', 'Нарезать стрим')}
    </button>
    <span className="muted">{t('note_start', 'Время зависит от записи и загрузки сервера. После запуска покажем статус очереди и ход обработки.')}</span>
    {quotaHint && <p className="quota-line" id="quotaLine" aria-live="polite">{quotaHint}</p>}
    {error && <p className="run-error" id="startError" role="alert">{error}
      {resend && <ResendVerification t={t} className="run-error__resend" onState={ignoreResendState} />}
    </p>}
  </div>
}
