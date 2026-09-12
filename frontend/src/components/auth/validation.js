/* Правила форм входа и регистрации.

   Чистые функции: ни DOM, ни сети, ни React. Поэтому их проверяет
   `node --test app/tests/test_account_ui.cjs`, а экраны только показывают
   результат.

   Возвращаются КОДЫ ошибок, а не готовый текст. Текст живёт в
   frontend/public/i18n.js на двух языках, и правило не должно знать, на каком
   языке открыт интерфейс: иначе одна и та же проверка существовала бы в двух
   вариантах, а перевод — в третьем месте. */

export const PASSWORD_MIN = 8;
export const NAME_MIN = 2;
export const NAME_MAX = 40;

/* Ступеней три, и это те же три ступени, которыми продукт объясняет качество
   нарезки (--res-fast / --res-rec / --res-pro). Проценты завели бы вторую
   шкалу того же смысла с другой разметкой. */
export const STRENGTH_NONE = 0;
export const STRENGTH_FAST = 1;
export const STRENGTH_REC = 2;
export const STRENGTH_PRO = 3;

// Классы символов считаются по латинице И кириллице: пароль «Стример2026» —
// это две группы, а не одна, и обратное было бы придиркой к языку ввода.
const CHAR_CLASSES = [/\p{Ll}/u, /\p{Lu}/u, /\d/, /[^\p{L}\d]/u];

/* Проверка адреса нарочно грубая: непустое имя, собака, домен с точкой, без
   пробелов. Настоящую проверку адреса делает только письмо на него, а строгая
   регулярка по RFC отклоняет живые адреса и создаёт ощущение поломки там, где
   всё в порядке. */
const EMAIL = /^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$/;

export function validateEmail(value) {
  const email = String(value ?? '').trim();
  if (!email) return 'email_required';
  return EMAIL.test(email) ? null : 'email_malformed';
}

export function validateName(value) {
  const name = String(value ?? '').trim();
  if (name.length < NAME_MIN) return 'name_short';
  if (name.length > NAME_MAX) return 'name_long';
  return null;
}

export function passwordStrength(value) {
  const password = String(value ?? '');
  if (password.length < PASSWORD_MIN) return STRENGTH_NONE;
  const classes = CHAR_CLASSES.filter((pattern) => pattern.test(password)).length;
  if (password.length >= 14 && classes >= 3) return STRENGTH_PRO;
  if (password.length >= 10 && classes >= 2) return STRENGTH_REC;
  return STRENGTH_FAST;
}

/* У входа пароль проверяется только на «непустой».

   Требовать здесь восемь символов нельзя: правило длины — про создание нового
   пароля, а не про ввод существующего. Пароль, выданный до появления правила,
   короче — и человек получил бы ошибку формы вместо ответа сервера, то есть
   не смог бы войти вообще. */
export function validateLogin(values = {}) {
  const errors = {};
  const email = validateEmail(values.email);
  if (email) errors.email = email;
  if (!String(values.password ?? '')) errors.password = 'password_required';
  return errors;
}

export function validateSignup(values = {}) {
  const errors = {};
  const name = validateName(values.name);
  if (name) errors.name = name;
  const email = validateEmail(values.email);
  if (email) errors.email = email;
  const password = String(values.password ?? '');
  if (!password) errors.password = 'password_required';
  else if (password.length < PASSWORD_MIN) errors.password = 'password_short';
  if (!values.terms) errors.terms = 'terms_required';
  return errors;
}

export function validate(mode, values) {
  return mode === 'signup' ? validateSignup(values) : validateLogin(values);
}

export function isValid(errors) {
  return Object.keys(errors).length === 0;
}
