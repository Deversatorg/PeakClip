/* Коды ошибок → тексты.

   Валидация возвращает коды и ничего не знает про язык (см. validation.js), а
   готовые строки живут в i18n.js. Эта таблица связывает одно с другим в одном
   месте: иначе каждая дорожка писала бы свой набор подписей, и они разошлись бы
   при первой же правке. Второй элемент пары — русский текст на случай, если
   ключа в словаре ещё нет: интерфейс покажет фразу, а не код. */

const TEXT = {
  email_required: ['auth_err_email_required', 'Укажите адрес почты'],
  email_malformed: ['auth_err_email_malformed', 'Похоже, в адресе опечатка'],
  password_required: ['auth_err_password_required', 'Введите пароль'],
  password_short: ['auth_err_password_short', 'Не меньше 8 символов'],
  name_short: ['auth_err_name_short', 'Имя из двух символов и длиннее'],
  name_long: ['auth_err_name_long', 'Имя не длиннее 40 символов'],
  terms_required: ['auth_err_terms_required', 'Без согласия аккаунт не создать'],
  server_unreachable: ['auth_err_server', 'Сервер аккаунтов не ответил. Попробуйте ещё раз'],
};

export function errorText(t, code) {
  const pair = TEXT[code];
  if (!pair) return '';
  return t(pair[0], pair[1]);
}

export const STRENGTH_TEXT = [
  ['auth_strength_short', 'Слишком короткий'],
  ['auth_strength_fast', 'Сойдёт'],
  ['auth_strength_rec', 'Крепкий'],
  ['auth_strength_pro', 'Надёжный'],
];

export function strengthText(t, strength) {
  const pair = STRENGTH_TEXT[strength] || STRENGTH_TEXT[0];
  return t(pair[0], pair[1]);
}
