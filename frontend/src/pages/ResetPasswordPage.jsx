import { useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useI18n } from '../useI18n';
import { errorText } from '../components/auth/messages';
import { PASSWORD_MIN } from '../components/auth/validation';
import '../components/auth/auth.css';

/* Куда ведёт ссылка из письма о сбросе пароля.

   Сброс выбивает все сессии, включая ту, из которой его делают: если пароль
   уводили, у того, кто увёл, доступ обязан кончиться сейчас. Поэтому после
   успеха здесь не «вы вошли», а «войдите с новым паролем». */
export default function ResetPasswordPage({ complete = false }) {
  const { t } = useI18n();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [password, setPassword] = useState('');
  const [state, setState] = useState('form');
  const [error, setError] = useState(null);
  const token = params.get('token') || '';

  const short = password.length > 0 && password.length < PASSWORD_MIN;

  async function submit(event) {
    event.preventDefault();
    if (!token) { setError('token_expired'); return; }
    if (password.length < PASSWORD_MIN) { setError('password_short'); return; }
    setState('sending');
    setError(null);
    try {
      const response = await fetch('/api/auth/password/reset', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token, password }),
      });
      if (response.ok) {
        // Replace the one-time secret in the address bar and browser history.
        // The completion URL also survives a page reload.
        navigate('/reset-password/complete', { replace: true });
        return;
      }
      const body = await response.json().catch(() => null);
      setError((body && body.detail) || 'server_unreachable');
    } catch {
      setError('server_unreachable');
    }
    setState('form');
  }

  if (complete) {
    return (
      <main className="shell auth-page">
        <section className="auth-page__card">
          <h1>{t('auth_reset_title', 'Новый пароль')}</h1>
          <p role="status">{t('auth_reset_done', 'Пароль изменён. Войдите с новым паролем')}</p>
          <p><Link to="/login">{t('auth_login', 'Войти')}</Link></p>
        </section>
      </main>
    );
  }

  return (
    <main className="shell auth-page">
      <section className="auth-page__card">
        <h1>{t('auth_reset_title', 'Новый пароль')}</h1>
        <p>{t('auth_reset_lede', 'Задайте пароль, которым будете входить')}</p>
        <form onSubmit={submit} noValidate>
          <label className="afield">
            <span className="afield__label">{t('auth_password', 'Пароль')}</span>
            <input
              className="afield__input"
              type="password"
              autoComplete="new-password"
              value={password}
              aria-invalid={short || error === 'password_short' ? 'true' : undefined}
              onChange={(event) => { setPassword(event.target.value); setError(null); }}
            />
          </label>
          {error && <p className="auth-page__error" role="alert">
            {errorText(t, error) || t('auth_err_server', 'The account server did not answer. Try again')}
          </p>}
          <button className="auth__submit" type="submit" disabled={state === 'sending'}>
            {state === 'sending' ? t('auth_recovery_pending', 'Отправляем')
              : t('auth_reset_submit', 'Сохранить пароль')}
          </button>
        </form>
      </section>
    </main>
  );
}
