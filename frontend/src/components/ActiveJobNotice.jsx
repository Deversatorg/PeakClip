import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { refreshAccount, useAccount } from '../useAccount';
import { useI18n } from '../useI18n';
import './active-job-notice.css';

export default function ActiveJobNotice() {
  const { account, ready } = useAccount();
  const { t } = useI18n();
  const email = ready ? account?.email : null;
  const [state, setState] = useState({ email: null, job: null, finished: false });

  useEffect(() => {
    if (!email) return undefined;
    let alive = true;
    let previous = null;
    let finished = false;
    let inFlight = false;

    const refresh = async () => {
      if (inFlight || document.visibilityState === 'hidden') return;
      inFlight = true;
      try {
        const response = await fetch('/api/account/active-job');
        if (response.status === 401) {
          setState({ email: null, job: null, finished: false });
          void refreshAccount();
          return;
        }
        if (!response.ok) return;
        const data = await response.json();
        if (!alive) return;
        const job = data.job || null;
        if (previous && !job) finished = true;
        if (job) finished = false;
        const justFinished = Boolean(previous && !job);
        previous = job;
        setState({ email, job, finished });
        if (justFinished) window.dispatchEvent(new Event('peakclip:job-finished'));
      } catch { /* Keep the last known state until the next poll. */ }
      finally { inFlight = false; }
    };

    refresh();
    const timer = window.setInterval(refresh, 5000);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('peakclip:job-created', refresh);
    window.addEventListener('peakclip:job-finished', refresh);
    return () => {
      alive = false;
      window.clearInterval(timer);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('peakclip:job-created', refresh);
      window.removeEventListener('peakclip:job-finished', refresh);
    };
  }, [email]);

  if (!email || state.email !== email || (!state.job && !state.finished)) return null;
  const { job } = state;
  const queued = job?.status === 'queued';
  const label = queued
    ? t('active_job_queued', 'Задача в очереди')
    : t('active_job_running', 'Идёт обработка');

  return (
    <div className="active-job-note" role="status" aria-live="polite">
      <div className="shell active-job-note__in">
        <span className="active-job-note__dot" aria-hidden="true" />
        <span className="active-job-note__text">
          {job ? (
            <><strong>{label}</strong>{job.title ? ` · ${job.title}` : ''}{!queued ? ` · ${job.percent}%` : ''}</>
          ) : (
            <strong>{t('active_job_finished', 'Задача завершилась')}</strong>
          )}
        </span>
        <Link className="active-job-note__link" to={job ? '/#run' : '/profile'}>
          {job ? t('active_job_open', 'Открыть прогресс') : t('active_job_history', 'Открыть историю')}
        </Link>
      </div>
    </div>
  );
}
