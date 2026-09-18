import { Navigate } from 'react-router-dom';
import { useAccount } from '../useAccount';
import { useAuthEnabled } from '../useLab';
import { useI18n } from '../useI18n';
import HistoryGuest from './profile/HistoryGuest';

/* Адрес /history. У вошедшего человека история живёт вкладкой профиля, туда и
   ведём: держать два экрана одного списка — значит однажды чинить не тот.

   Гостя пересылать некуда: в профиле он увидел бы «войдите», потеряв по пути и
   адрес, и ответ на вопрос, зачем вход нужен. Поэтому гость остаётся здесь и
   получает разговор об этом (HistoryGuest).

   У локального инструмента аккаунтов нет вовсе — там история не «после
   входа», а «не про эту сборку», и текст другой. */
export default function HistoryPage() {
  const { t } = useI18n();
  const authEnabled = useAuthEnabled();
  const { account, ready } = useAccount();

  // Сервер ещё не ответил, есть ли аккаунты и вошли ли мы. Надпись вместо
  // пустоты: пустая страница читается как поломка.
  if (authEnabled === null || (authEnabled && !ready)) {
    return (
      <div className="shell" style={{ paddingTop: 'var(--s7)' }}>
        <p className="lede">{t('hguest_loading', 'Открываю историю…')}</p>
      </div>
    );
  }

  if (!authEnabled) {
    return (
      <div className="shell" style={{ paddingTop: 'var(--s7)', paddingBottom: 'var(--s8)' }}>
        <h1>{t('prof_tab_history', 'История клипов')}</h1>
        <p className="lede" style={{ marginTop: 'var(--s3)' }}>
          {t('hguest_local',
            'История хранится у аккаунта, а этот сервер запущен как локальный инструмент '
            + 'без аккаунтов. Готовые клипы лежат в папке output рядом с приложением.')}
        </p>
      </div>
    );
  }

  if (!account) {
    return <div className="shell"><HistoryGuest t={t} /></div>;
  }

  return <Navigate to="/profile?tab=history" replace />;
}
