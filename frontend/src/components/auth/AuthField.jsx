import { useId, useState } from 'react';

/* Одно поле формы: подпись сверху, ошибка снизу.

   Подпись стоит над полем, а не внутри: placeholder вместо подписи исчезает
   ровно в тот момент, когда человек начинает заполнять, и проверить введённое
   становится нечем.

   Ошибка связана с полем через aria-describedby, а само поле помечено
   aria-invalid — иначе о ней знает только зрячий пользователь. */

export default function AuthField({
  label,
  type = 'text',
  value,
  onChange,
  onBlur,
  error,
  autoComplete,
  placeholder,
  peekLabels,
}) {
  const id = useId();
  const [shown, setShown] = useState(false);
  const isPassword = type === 'password';
  const errorId = `${id}-err`;

  return (
    <div className="afield">
      <label className="afield__label" htmlFor={id}>{label}</label>
      <div className="afield__wrap">
        <input
          className={'afield__input' + (isPassword && peekLabels ? ' afield__input--peek' : '')}
          id={id}
          type={isPassword && shown ? 'text' : type}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          onBlur={onBlur}
          autoComplete={autoComplete}
          placeholder={placeholder}
          aria-invalid={error ? 'true' : undefined}
          aria-describedby={error ? errorId : undefined}
        />
        {isPassword && peekLabels ? (
          <button
            type="button"
            className="afield__peek"
            onClick={() => setShown((on) => !on)}
            aria-pressed={shown}
          >
            {shown ? peekLabels.hide : peekLabels.show}
          </button>
        ) : null}
      </div>
      {error ? <span className="afield__err" id={errorId}>{error}</span> : null}
    </div>
  );
}
