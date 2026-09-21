import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useI18n } from '../useI18n';
import { errorText } from '../components/auth/messages';
import ResendVerification from '../components/auth/ResendVerification';
import { refreshAccount, useAccount } from '../useAccount';

/* Куда ведёт ссылка из письма-подтверждения.

   Страница ничего не спрашивает: токен уже в адресе, остаётся его отдать
   серверу. Поэтому здесь три состояния — «проверяю», «готово» и «ссылка не
   подошла».

   У третьего есть выход: ссылка живёт сутки и одноразовая, и открывают её
   часто уже устаревшей — письмо пролежало в спаме, его открыли второй раз.
   Раньше на этом месте был тупик. Теперь вошедшему — кнопка нового письма,
   гостю — подсказка войти: письмо выписывается на аккаунт, а какой аккаунт
   у гостя, сервер не знает. */
export default function VerifyEmailPage() {
  const { t } = useI18n();
  const { account, ready } = useAccount();
  const [params] = useSearchParams();
  const token = params.get('token');
  // Ссылка без токена — это сразу «не подошла», и знать это можно до запроса:
  // состояние выводится при отрисовке, а не доставляется эффектом.
  const [state, setState] = useState(token ? 'checking' : 'failed');
  const [error, setError] = useState(token ? null : 'token_expired');

  useEffect(() => {
    if (!token) return undefined;
    let alive = true;
    fetch('/api/auth/email/verify', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token }),
    })
      .then(async (response) => {
        if (!alive) return;
        if (response.ok) {
          setState('done');
          // Состояние аккаунта в браузере ещё считает адрес неподтверждённым:
          // подтвердил-то сервер. Без этого человек вернулся бы на главную и
          // снова увидел просьбу подтвердить почту — до перезагрузки страницы.
          refreshAccount();
          return;
        }
        const body = await response.json().catch(() => null);
        setError((body && body.detail) || 'server_unreachable');
        setState('failed');
      })
      .catch(() => { if (alive) { setError('server_unreachable'); setState('failed'); } });
    return () => { alive = false; };
  }, [token]);

  return (
    <main className="shell auth-page">
      <h1>{t('auth_verify_title', 'Подтверждение адреса')}</h1>
      {state === 'checking' && <p>{t('auth_verify_progress', 'Проверяю ссылку…')}</p>}
      {state === 'done' && (
        <p role="status">{t('auth_verify_done', 'Адрес подтверждён. Можно нарезать клипы')}</p>
      )}
      {state === 'failed' && <p role="alert">{errorText(t, error)}</p>}
      {state === 'failed' && ready && account && account.emailVerified === false && (
        <p><ResendVerification t={t} /></p>
      )}
      {state === 'failed' && ready && !account && (
        <p>
          {t('auth_verify_signin', 'Войдите — и в плашке вверху страницы можно будет получить новое письмо.')}{' '}
          <Link to="/login">{t('acct_enter', 'Войти')}</Link>
        </p>
      )}
      <p><Link to="/">{t('auth_verify_home', 'На главную')}</Link></p>
    </main>
  );
}
