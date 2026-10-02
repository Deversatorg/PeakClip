import { useState } from 'react';
import AuthField from './AuthField';
import { errorText } from './messages';

/* Дорожка входа.

   Веса намеренно другие, чем у регистрации: два поля, короткое пояснение,
   крупная кнопка. Цель здесь — вернуться, а не начать, и форма не должна
   выглядеть работой.

   Пароль проверяется только на «непустой» — почему, объяснено в validation.js. */

export default function LoginPane({
  values, errors, onChange, onBlur, onSubmit, pending, onSwitch, t, titleId,
}) {
  const [hint, setHint] = useState(false);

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
        <button type="button" className="auth__link" onClick={() => setHint(true)}>
          {t('auth_forgot', 'Забыли пароль?')}
        </button>
      </div>

      {hint ? (
        <p className="auth__note" role="status">
          {t('auth_forgot_note',
            'Запрос на восстановление пока недоступен в этой форме. Если у вас уже есть ссылка для сброса пароля, откройте её из письма.')}
        </p>
      ) : null}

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
