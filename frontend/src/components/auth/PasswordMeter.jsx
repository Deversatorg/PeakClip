import { STRENGTH_NONE } from './validation';
import { strengthText } from './messages';

/* Сила пароля тремя ступенями.

   Ступени, а не проценты: тремя ступенями продукт уже объясняет качество
   нарезки, и цвета здесь те же (--res-fast, --res-rec, --res-pro). Проценты
   завели бы вторую шкалу того же смысла с другой разметкой.

   Подпись объявлена через aria-live="polite": человек, который не видит цвет
   ступеней, узнаёт результат словами, но не перебивает себе ввод — сообщение
   доедет в паузе. */

export default function PasswordMeter({ strength, hasValue, t }) {
  const hint = hasValue
    ? strengthText(t, strength)
    : t('auth_strength_idle', 'От 8 символов; длиннее и разнообразнее — надёжнее');

  return (
    <div className="pmeter">
      <div className="pmeter__steps" aria-hidden="true">
        {[1, 2, 3].map((step) => (
          <span key={step} className={'pmeter__step' + (strength >= step ? ' is-on' : '')} />
        ))}
      </div>
      <span
        className="pmeter__hint"
        aria-live="polite"
        data-strength={hasValue ? strength : STRENGTH_NONE}
      >
        {hint}
      </span>
    </div>
  );
}
