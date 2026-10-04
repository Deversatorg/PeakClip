import { useState } from 'react';
import AuthField from './AuthField';
import { errorText } from './messages';
import { validateEmail } from './validation';

/* Дорожка входа.

   Веса намеренно другие, чем у регистрации: два поля, короткое пояснение,
   крупная кнопка. Цель здесь — вернуться, а не начать, и форма не должна
   выглядеть работой.

   Пароль проверяется только на «непустой» — почему, объяснено в validation.js. */

export default function LoginPane({
  values, errors, onChange, onBlur, onSubmit, pending, onSwitch, t, titleId,
}) {
  const [recovering, setRecovering] = useState(false);
  const [recoveryEmail, setRecoveryEmail] = useState(values.email);
  const [recoveryError, setRecoveryError] = useState(null);
  const [recoveryState, setRecoveryState] = useState('form');

  async function requestRecovery(event) {
    event.preventDefault();
    const validationError = validateEmail(recoveryEmail);
    if (validationError) { setRecoveryError(validationError); return; }
    setRecoveryState('sending');
    setRecoveryError(null);
    try {
      const response = await fetch('/api/auth/password/forgot', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: recoveryEmail.trim() }),
      });
      if (response.ok) { setRecoveryState('sent'); return; }
      const body = await response.json().catch(() => null);
      setRecoveryError(body?.detail && errorText(t, body.detail)
        ? body.detail : 'server_unreachable');
    } catch {
      setRecoveryError('server_unreachable');
    }
    setRecoveryState('form');
  }

  if (recovering) {
    return (
      <form className="auth__pane auth__pane--login" onSubmit={requestRecovery} noValidate>
        <h2 className="auth__title" id={titleId}>{t('auth_recovery_title', 'Восстановление пароля')}</h2>
        {recoveryState === 'sent' ? (
          <>
            <p className="auth__lede" role="status">
              {t('auth_recovery_sent', 'Если для этого адреса есть аккаунт, проверьте почту. Если вы уже запрашивали ссылку, воспользуйтесь предыдущим письмом или повторите через 10 минут.')}
            </p>
            <button type="button" className="auth__link" onClick={() => {
              setRecovering(false);
              setRecoveryState('form');
            }}>
              {t('auth_recovery_back', 'Вернуться ко входу')}
            </button>
          </>
        ) : (
          <>
            <p className="auth__lede">
              {t('auth_recovery_lede', 'Укажите адрес аккаунта. Если он зарегистрирован, на него придёт ссылка для сброса пароля.')}
            </p>
            <div className="auth__fields">
              <AuthField
                label={t('auth_email', 'Почта')}
                type="email"
                autoComplete="email"
                placeholder="you@example.com"
                value={recoveryEmail}
                onChange={(value) => { setRecoveryEmail(value); setRecoveryError(null); }}
                error={recoveryError && !['server_unreachable', 'rate_limited'].includes(recoveryError)
                  ? errorText(t, recoveryError) : null}
              />
            </div>
            {recoveryError === 'server_unreachable' || recoveryError === 'rate_limited' ? (
              <p className="auth__note" role="alert">{errorText(t, recoveryError)}</p>
            ) : null}
            <button className="auth__submit" type="submit" disabled={recoveryState === 'sending'}>
              {recoveryState === 'sending'
                ? t('auth_recovery_pending', 'Отправляем')
                : t('auth_recovery_submit', 'Отправить ссылку')}
            </button>
            <div className="auth__foot">
              <button type="button" className="auth__link" onClick={() => setRecovering(false)}>
                {t('auth_recovery_back', 'Вернуться ко входу')}
              </button>
            </div>
          </>
        )}
      </form>
    );
  }

  return (
    <form className="auth__pane auth__pane--login" onSubmit={onSubmit} noValidate>
      <h2 className="auth__title" id={titleId}>{t('auth_login_title', 'С возвращением')}</h2>
      <p className="auth__lede">
        {t('auth_login_lede',
          'Продолжим с того места, где остановились. История клипов и настройки привязаны к аккаунту PeakClip.')}
      </p>

      <div className="auth__fields">
        <AuthField
          label={t('auth_email', 'Почта')}
          type="email"
          autoComplete="email"
          placeholder="you@example.com"
          value={values.email}
          onChange={(value) => onChange('email', value)}
          onBlur={() => onBlur('email')}
          error={errorText(t, errors.email)}
        />
        <AuthField
          label={t('auth_password', 'Пароль')}
          type="password"
          autoComplete="current-password"
          value={values.password}
          onChange={(value) => onChange('password', value)}
          onBlur={() => onBlur('password')}
          error={errorText(t, errors.password)}
          peekLabels={{ show: t('auth_peek_show', 'Показать'), hide: t('auth_peek_hide', 'Скрыть') }}
        />
      </div>

      <div className="auth__row">
        <label className="auth__check">
          <input
            type="checkbox"
            checked={values.remember}
            onChange={(event) => onChange('remember', event.target.checked)}
          />
          <span>{t('auth_remember', 'Запомнить меня на этой машине')}</span>
        </label>
        <button type="button" className="auth__link" onClick={() => {
          setRecoveryEmail(values.email);
          setRecoveryError(null);
          setRecovering(true);
        }}>
          {t('auth_forgot', 'Забыли пароль?')}
        </button>
      </div>

      <button className="auth__submit" type="submit" disabled={pending}>
        {pending ? <span className="auth__led" aria-hidden="true" /> : null}
        {pending ? t('auth_login_pending', 'Проверяю') : t('auth_login_submit', 'Войти')}
      </button>

      <div className="auth__foot">
        <span>{t('auth_no_account', 'Ещё нет аккаунта?')}</span>
        <button type="button" className="auth__link" onClick={onSwitch}>
          {t('auth_go_signup', 'Зарегистрироваться')}
        </button>
      </div>
    </form>
  );
}
