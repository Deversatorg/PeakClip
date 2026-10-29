import { useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useI18n } from '../useI18n';
import { errorText, responseErrorCode } from '../components/auth/messages';
import { PASSWORD_MIN } from '../components/auth/validation';
import { refreshAccount } from '../useAccount';

// Внутри <main> из Layout: своя страница — блок, а не второй <main>. Отступы —
// как у соседних служебных страниц (HistoryPage): класса auth-page в стилях нет.
const PAGE_STYLE = { paddingTop: 'var(--s7)', paddingBottom: 'var(--s8)' };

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
        // Сервер погасил все сессии, включая эту, — шапка не должна дальше
        // показывать вошедшего человека с профилем, который уже не откроется.
        refreshAccount();
        setState('done');
        // Одноразовый токен не должен оставаться в адресе и истории браузера.
        navigate('/reset-password/complete', { replace: true });
        return;
      }
      const body = await response.json().catch(() => null);
      // Без токена в адресе или с паролем длиннее 128 сервер отвечает 422
      // списком полей — раньше он попадал сюда как есть и полоса была пустой.
      setError(responseErrorCode(response.status, body));
    } catch {
      setError('server_unreachable');
    }
    setState('form');
  }

  if (complete) {
    return (
      <div className="shell auth-page" style={PAGE_STYLE}>
        <h1>{t('auth_reset_title', 'Новый пароль')}</h1>
        <p role="status">{t('auth_reset_done', 'Пароль изменён. Войдите с новым паролем')}</p>
        <p><Link to="/login">{t('auth_login', 'Войти')}</Link></p>
      </div>
    );
  }

  return (
    <div className="shell auth-page" style={PAGE_STYLE}>
      <h1>{t('auth_reset_title', 'Новый пароль')}</h1>
      <p>{t('auth_reset_lede', 'Задайте пароль, которым будете входить')}</p>
      <form onSubmit={submit} noValidate>
        <label className="field">
          <span className="field__label">{t('auth_password', 'Пароль')}</span>
          <input
            className="field__input"
            type="password"
            autoComplete="new-password"
            value={password}
            aria-invalid={short ? 'true' : undefined}
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>
        {error && <p className="auth__banner" role="alert">{errorText(t, error)}</p>}
        <button className="btn btn--primary" type="submit" disabled={state === 'sending'}>
          {t('auth_reset_submit', 'Сохранить пароль')}
        </button>
      </form>
    </div>
  );
}
