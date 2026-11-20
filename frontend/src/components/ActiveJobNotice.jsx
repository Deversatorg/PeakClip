import { useEffect } from 'react';
import { Link } from 'react-router-dom';
import { streamJobLink } from '../features/run/streamModel';
import { useRunStore } from '../features/run/useRunStore';
import { useAccount } from '../useAccount';
import { useI18n } from '../useI18n';
import './active-job-notice.css';

/* Баннер идущей задачи (P dc9e16c/feaa8bb). Своего опроса нет: он читает тот же
   RunStore, что шапка и форма, — один GET /api/jobs/active при подписке,
   возвращении на вкладку и раз в 10 секунд, пока задание идёт; на главной —
   опрос самого задания. Смена аккаунта начинает новую эпоху стора, поэтому
   чужое задание и чужое «завершилась» не показываются. */
export default function ActiveJobNotice() {
  const { account, ready } = useAccount();
  const { t } = useI18n();
  const enabled = Boolean(ready && account?.email);
  const run = useRunStore(enabled);

  useEffect(() => {
    // Профиль перечитывает историю, когда задача кончилась.
    if (enabled && run.ended) window.dispatchEvent(new Event('peakclip:job-finished'));
  }, [enabled, run.ended]);

  if (!enabled || (!run.active && !run.ended)) return null;
  const queued = run.status === 'queued';
  const live = run.jobKind === 'stream';
  const label = live ? t('stream_active', 'Идёт лайв-нарезка') : queued
    ? t('active_job_queued', 'Задача в очереди')
    : run.status === 'publishing'
      ? t('status_publishing', 'Публикация клипов')
      : t('active_job_running', 'Идёт обработка');
  const shown = run.status === 'publishing' && typeof run.percent === 'number'
    ? Math.min(99, Math.max(98, run.percent)) : run.percent;
  const percent = !live && !queued && typeof shown === 'number' ? ` · ${Math.floor(shown)}%` : '';

  return (
    <div className="active-job-note" role="status" aria-live="polite">
      <div className="shell active-job-note__in">
        <span className="active-job-note__dot" aria-hidden="true" />
        <span className="active-job-note__text">
          {run.active ? (
            <><strong>{label}</strong>{run.title ? ` · ${run.title}` : ''}{percent}</>
          ) : (
            <strong>{t('active_job_finished', 'Задача завершилась')}</strong>
          )}
        </span>
        <Link className="active-job-note__link" to={run.active ? live && run.jobId ? streamJobLink(run.jobId) : '/#run' : '/profile'}>
          {run.active ? t('active_job_open', 'Открыть прогресс') : t('active_job_history', 'Открыть историю')}
        </Link>
      </div>
    </div>
  );
}
