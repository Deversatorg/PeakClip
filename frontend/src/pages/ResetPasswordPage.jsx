import { useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useI18n } from '../useI18n';
import { errorText, responseErrorCode } from '../components/auth/messages';
import { PASSWORD_MIN } from '../components/auth/validation';
import { refreshAccount } from '../useAccount';
import AuthField from '../components/auth/AuthField';
import '../components/auth/auth.css';

// Внутри <main> из Layout: своя страница — блок, а не второй <main>. Вид —
// карточка .auth-page__card и поле AuthField из окна входа (auth.css): без
// карточки сетка .auth-page растягивала заголовок, текст и форму на весь
// экран, а классов field__* в стилях нет вовсе.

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

  // Короткий пароль — ошибка самого поля, а не общая полоса: показываем её
  // под полем после попытки сохранить и убираем, как только пароль поправили.
  const fieldError = error === 'password_short' ? errorText(t, error) : null;
  const bannerError = error && error !== 'password_short' ? error : null;

  function change(value) {
    setPassword(value);
    if (error === 'password_short' && value.length >= PASSWORD_MIN) setError(null);
  }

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
      <div className="shell auth-page">
        <div className="auth-page__card">
          <h1>{t('auth_reset_title', 'Новый пароль')}</h1>
          <p role="status">{t('auth_reset_done', 'Пароль изменён. Войдите с новым паролем')}</p>
          <Link className="auth__submit auth-page__action" to="/login">{t('auth_login', 'Войти')}</Link>
        </div>
      </div>
    );
  }

  return (
    <div className="shell auth-page">
      <div className="auth-page__card">
        <h1>{t('auth_reset_title', 'Новый пароль')}</h1>
        <p>{t('auth_reset_lede', 'Задайте пароль, которым будете входить')}</p>
        <form onSubmit={submit} noValidate>
          <AuthField
            label={t('auth_password', 'Пароль')}
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={change}
            error={fieldError}
            peekLabels={{ show: t('auth_peek_show', 'Показать'), hide: t('auth_peek_hide', 'Скрыть') }}
          />
          {bannerError && <p className="auth__banner" role="alert">{errorText(t, bannerError)}</p>}
          <button className="auth__submit" type="submit" disabled={state === 'sending'}>
            {t('auth_reset_submit', 'Сохранить пароль')}
          </button>
        </form>
      </div>
    </div>
  );
}
