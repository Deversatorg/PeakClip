import { useEffect, useRef, useState } from 'react';
import { errorText } from './messages';
import { PASSWORD_MIN } from './validation';
import './auth.css';

/* Маленькая форма «подтвердите паролем» на месте кнопки.

   Отдельным окном это делать не стоит: окно входа уже есть, и второе поверх
   профиля читалось бы как ошибка. Здесь ровно одно-два поля, они появляются на
   месте нажатой кнопки и исчезают по Esc.

   Одна форма на два действия — смену пароля и удаление аккаунта, — потому что
   различаются они только вторым полем и подписью кнопки. Разъехаться в двух
   копиях они успели бы к первой же правке. */
export default function SecretPrompt({
  title, submitLabel, danger = false, withNewPassword = false,
  // Подтверждение адресом почты вместо пароля: у аккаунта из входа через
  // Google пароля нет, и спрашивать его — тупик.
  confirmByEmail = false,
  pending, error, onSubmit, onCancel, t,
}) {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [localError, setLocalError] = useState(null);
  const firstFieldRef = useRef(null);

  useEffect(() => {
    if (firstFieldRef.current) firstFieldRef.current.focus();
  }, []);

  function keyDown(event) {
    if (event.key === 'Escape') {
      event.stopPropagation();
      onCancel();
    }
  }

  function submit(event) {
    event.preventDefault();
    if (!current) {
      setLocalError(confirmByEmail ? 'email_required' : 'password_required');
      return;
    }
    if (withNewPassword && next.length < PASSWORD_MIN) {
      setLocalError('password_short');
      return;
    }
    setLocalError(null);
    onSubmit(current, next);
  }

  return (
    <form className="secretprompt" onSubmit={submit} onKeyDown={keyDown} noValidate>
      <p className="secretprompt__title">{title}</p>

      {/* Поля — в оформлении окна входа (afield__* в auth.css): классов
          field__* в стилях нет, и здесь стояли голые белые поля браузера. */}
      <label className="afield">
        <span className="afield__label">
          {confirmByEmail ? t('auth_email', 'Почта') : t('auth_password', 'Пароль')}
        </span>
        <span className="afield__wrap">
          <input
            ref={firstFieldRef}
            className="afield__input"
            type={confirmByEmail ? 'email' : 'password'}
            autoComplete={confirmByEmail ? 'off' : 'current-password'}
            value={current}
            onChange={(event) => setCurrent(event.target.value)}
          />
        </span>
      </label>

      {withNewPassword ? (
        <label className="afield">
          <span className="afield__label">{t('set_password_new', 'Новый пароль')}</span>
          <span className="afield__wrap">
            <input
              className="afield__input"
              type="password"
              autoComplete="new-password"
              value={next}
              onChange={(event) => setNext(event.target.value)}
            />
          </span>
        </label>
      ) : null}

      {(localError || error) ? (
        <p className="auth__banner" role="alert">
          {/* Здесь спрашивают только пароль: общий текст входа «Адрес или
              пароль не подошли» говорил об адресе, которого никто не вводил. */}
          {errorText(t, !localError && error === 'credentials_invalid'
            ? 'current_password_invalid' : localError || error)}
        </p>
      ) : null}

      <div className="secretprompt__acts">
        <button
          type="submit"
          className={'prof__chip' + (danger ? ' prof__chip--danger' : '')}
          disabled={pending}
        >
          {submitLabel}
        </button>
        <button type="button" className="prof__chip" onClick={onCancel}>
          {t('set_cancel', 'Отмена')}
        </button>
      </div>
    </form>
  );
}
