import { useState } from 'react';
import AuthField from './AuthField';
import { errorText } from './messages';
import { validateEmail } from './validation';
import { requestPasswordReset } from '../../useAccount';

/* Дорожка входа.

   Веса намеренно другие, чем у регистрации: два поля, короткое пояснение,
   крупная кнопка. Цель здесь — вернуться, а не начать, и форма не должна
   выглядеть работой.

   Пароль проверяется только на «непустой» — почему, объяснено в validation.js. */

export default function LoginPane({
  values, errors, onChange, onBlur, onSubmit, pending, onSwitch, t, titleId,
}) {
  /* «Забыли пароль?» шлёт письмо со ссылкой на адрес из поля «Почта».
     Раньше кнопка показывала заглушку «восстановление появится вместе с
     сервером» — сервер давно есть, а человек без пароля оставался без входа.
     null | {email, sending} | {email, sent} | {email, error: код} */
  const [stored, setReset] = useState(null);
  const email = String(values.email ?? '').trim();
  // Другой адрес — прежнее «отправили на …» уже не про него.
  const reset = stored && stored.email === email ? stored : null;

  async function forgot() {
    if (validateEmail(email)) {
      setReset({ email, error: 'need_email' });
      return;
    }
    setReset({ email, sending: true });
    const outcome = await requestPasswordReset(email);
    setReset(outcome.ok ? { email, sent: true } : { email, error: outcome.error });
  }

  let resetNote = null;
  if (reset?.sending) {
    resetNote = t('auth_forgot_sending', 'Отправляю письмо…');
  } else if (reset?.sent) {
    resetNote = t('auth_forgot_sent',
      'Если на {email} есть аккаунт, мы отправили на него ссылку для нового пароля. Она действует час.')
      .replace('{email}', reset.email);
  } else if (reset?.error === 'need_email') {
    resetNote = t('auth_forgot_need_email',
      'Впишите адрес почты выше — пришлём на него ссылку для нового пароля');
  } else if (reset?.error) {
    resetNote = errorText(t, reset.error) || errorText(t, 'server_unreachable');
  }

  return (
    <form className="auth__pane auth__pane--login" onSubmit={onSubmit} noValidate>
      <h2 className="auth__title" id={titleId}>{t('auth_login_title', 'С возвращением')}</h2>
      <p className="auth__lede">
        {t('auth_login_lede',
          'Продолжим с того места, где остановились: история нарезки и готовые клипы ждут в аккаунте.')}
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
        <button type="button" className="auth__link" onClick={forgot}
                disabled={Boolean(reset?.sending)}>
          {t('auth_forgot', 'Забыли пароль?')}
        </button>
      </div>

      {resetNote ? (
        <p className="auth__note" role="status">{resetNote}</p>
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
