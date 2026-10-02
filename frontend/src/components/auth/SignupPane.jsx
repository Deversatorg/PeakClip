import AuthField from './AuthField';
import PasswordMeter from './PasswordMeter';
import { errorText } from './messages';
import { passwordStrength } from './validation';

/* Дорожка регистрации.

   Тяжелее входа намеренно: три поля, шкала пароля, согласие. Заголовок крупнее
   и подчёркнут кислотным штрихом — различие целей даётся весом, а не другим
   оформлением, иначе два окна одного механизма выглядели бы как два разных
   продукта. */

export default function SignupPane({
  values, errors, onChange, onBlur, onSubmit, pending, onSwitch, t, titleId,
}) {
  const strength = passwordStrength(values.password);

  return (
    <form className="auth__pane auth__pane--signup" onSubmit={onSubmit} noValidate>
      <h2 className="auth__title" id={titleId}>{t('auth_signup_title', 'Свой аккаунт')}</h2>
      <p className="auth__lede">
        {t('auth_signup_lede',
          'Бесплатный пилот доступен по приглашению. Аккаунт сохраняет историю нарезки и настройки между запусками.')}
      </p>

      <div className="auth__fields">
        <AuthField
          label={t('auth_name', 'Как к вам обращаться')}
          autoComplete="name"
          placeholder={t('auth_name_ph', 'Имя или ник')}
          value={values.name}
          onChange={(value) => onChange('name', value)}
          onBlur={() => onBlur('name')}
          error={errorText(t, errors.name)}
        />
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
        <div>
          <AuthField
            label={t('auth_password', 'Пароль')}
            type="password"
            autoComplete="new-password"
            value={values.password}
            onChange={(value) => onChange('password', value)}
            onBlur={() => onBlur('password')}
            error={errorText(t, errors.password)}
            peekLabels={{ show: t('auth_peek_show', 'Показать'), hide: t('auth_peek_hide', 'Скрыть') }}
          />
          <PasswordMeter strength={strength} hasValue={Boolean(values.password)} t={t} />
        </div>
        <AuthField
          label={t('auth_invite_code', 'Код приглашения')}
          placeholder={t('auth_invite_ph', 'Код приглашения обязателен')}
          value={values.inviteToken || ''}
          onChange={(value) => onChange('inviteToken', value)}
          onBlur={() => onBlur('inviteToken')}
          error={errorText(t, errors.inviteToken)}
        />
      </div>

      <label className="auth__check" style={{ marginTop: 'var(--s4)' }}>
        <input
          type="checkbox"
          checked={values.terms}
          onChange={(event) => onChange('terms', event.target.checked)}
          aria-invalid={errors.terms ? 'true' : undefined}
        />
        <span>
          {t('auth_terms', 'Я понимаю, что в пилоте записи обрабатываются на сервере PeakClip')}
        </span>
      </label>
      {errors.terms ? (
        <span className="afield__err" style={{ marginTop: 'var(--s2)' }}>
          {errorText(t, errors.terms)}
        </span>
      ) : null}

      <button className="auth__submit" type="submit" disabled={pending}>
        {pending ? <span className="auth__led" aria-hidden="true" /> : null}
        {pending ? t('auth_signup_pending', 'Создаю') : t('auth_signup_submit', 'Создать аккаунт')}
      </button>

      <div className="auth__foot">
        <span>{t('auth_have_account', 'Аккаунт уже есть?')}</span>
        <button type="button" className="auth__link" onClick={onSwitch}>
          {t('auth_go_login', 'Войти')}
        </button>
      </div>
    </form>
  );
}
