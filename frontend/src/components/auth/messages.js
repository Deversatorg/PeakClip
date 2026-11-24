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
  terms_outdated: ['auth_err_terms_outdated', 'Условия пилота изменились. Прочитайте их и подтвердите снова'],
  server_unreachable: ['auth_err_server', 'Сервер аккаунтов не ответил. Попробуйте ещё раз'],

  /* Дальше — коды, которые присылает сервер (app/api/routers/auth.py). Формы
     проверяют ввод сами и до отправки, но «адрес занят» и «пароль не подошёл»
     знает только он.

     credentials_invalid один и на неизвестный адрес, и на неверный пароль —
     это не небрежность сервера, а намеренно неразличимый ответ: иначе форма
     входа превращается в проверялку «есть ли здесь такой аккаунт». Текст
     обязан быть таким же общим, иначе смысл теряется. */
  email_taken: ['auth_err_email_taken', 'На этот адрес уже есть аккаунт'],
  credentials_invalid: ['auth_err_credentials', 'Адрес или пароль не подошли'],
  email_not_verified: ['auth_err_unverified',
    'Сначала подтвердите адрес почты: ссылка — в письме, которое пришло при регистрации'],
  rate_limited: ['auth_err_rate_limited', 'Слишком много попыток. Подождите минуту'],
  password_work_busy: ['auth_err_password_work_busy', 'Сервер сейчас занят. Повторите через пару секунд'],
  token_expired: ['auth_err_token_expired', 'Ссылка устарела или уже использована'],
  // Почтовый сервис не принял письмо. Причина — в журнале сервера: человеку
  // её подробности ничего не дадут, а повторить через пару минут — может.
  mail_failed: ['auth_err_mail_failed',
    'Письмо не ушло: почтовый сервис отказал. Попробуйте через пару минут'],
  // До почтового сервиса не достучались — сервис при этом ничего не
  // отказывал, и говорить «отказал» было бы неправдой: дело в связи.
  mail_unreachable: ['auth_err_mail_unreachable',
    'Не удалось связаться с почтовым сервисом — похоже, пропадает связь. Попробуйте ещё раз через минуту'],
  invite_required: ['auth_err_invite_required', 'Для регистрации требуется код приглашения'],
  invite_invalid: ['auth_err_invite_invalid', 'Неверный код приглашения'],
  invite_used: ['auth_err_invite_used', 'Этот код приглашения уже использован'],
  invite_expired: ['auth_err_invite_expired', 'Срок действия приглашения истёк'],
  invite_mismatch: ['auth_err_invite_mismatch', 'Приглашение выписано на другой адрес электронной почты'],

  // Удаление аккаунта без пароля (вход через Google) подтверждается адресом.
  confirm_mismatch: ['auth_err_confirm_mismatch', 'Адрес почты не совпал'],
  active_job: ['auth_err_active_job', 'Дождитесь завершения текущей нарезки или перерисовки клипа, затем повторите удаление'],
  footage_busy: ['auth_err_footage_busy',
    'Аккаунт не удалён: дождитесь завершения работы с видео или попробуйте позже'],
  render_queue_unavailable: ['auth_err_render_queue_unavailable',
    'Очередь обработки временно недоступна. Аккаунт не удалён; попробуйте позже'],

  /* Вход через Google. Эти коды приходят не ответом API, а в адресе возврата
     на окно входа (/login?auth_error=...): обмен с Google идёт переходами
     страниц, и отдать ошибку в JSON там некому. */
  google_off: ['auth_err_google_off', 'Вход через Google на этом сервере не настроен'],
  google_denied: ['auth_err_google_denied', 'Вход через Google отменён'],
  google_state: ['auth_err_google_state',
    'Вход через Google прервался. Нажмите кнопку ещё раз'],
  google_failed: ['auth_err_google_failed',
    'Google не подтвердил вход. Попробуйте ещё раз через минуту'],
  google_unverified: ['auth_err_google_unverified',
    'У этого Google-аккаунта не подтверждён адрес почты'],
  /* Не коды сервера, а то, во что responseErrorCode превращает ответы без
     кода: отказ проверки формы (422) и истёкшую сессию (401). */
  password_long: ['auth_err_password_long', 'Не длиннее 128 символов'],
  invalid_input: ['auth_err_invalid_input',
    'Сервер не принял данные формы. Проверьте поля и попробуйте ещё раз'],
  session_expired: ['auth_err_session_expired', 'Сессия закончилась — войдите заново'],
  // credentials_invalid там, где спрашивают только пароль (SecretPrompt).
  current_password_invalid: ['auth_err_current_password', 'Пароль не подошёл'],
  google_invite_required: ['auth_err_google_invite_required',
    'Для первого входа нужен инвайт: создайте аккаунт по ссылке приглашения'],
};

export function errorText(t, code) {
  const pair = TEXT[code];
  if (!pair) return '';
  return t(pair[0], pair[1]);
}

/* Код ошибки по ответу сервера — для любого запроса из экранов аккаунта.

   Свои коды сервер присылает строкой в `detail`, но не всё приходит кодом.
   Отказ проверки формы (422) — это список полей: проверка адреса в браузере
   нарочно грубая, и «ivan..petrov@gmail.com» доходит до сервера. Раньше такой
   ответ показывался как «сервер не ответил». Истёкшая сессия (401 «Нужно
   войти») и прочие ответы фразой давали пустую полосу ошибки: для фразы в
   таблице текста нет. */
export function responseErrorCode(status, body) {
  const detail = body && body.detail;
  if (typeof detail === 'string' && TEXT[detail]) return detail;
  if (status === 422 && Array.isArray(detail)) {
    for (const item of detail) {
      const loc = Array.isArray(item && item.loc) ? item.loc : [];
      const field = loc[loc.length - 1];
      if (field === 'email') return 'email_malformed';
      if (field === 'token') return 'token_expired';
      if (field === 'name') return 'name_long';
      if (field === 'current_password') return 'password_required';
      if (field === 'password' || field === 'new_password') {
        return item.type === 'string_too_long' ? 'password_long' : 'password_short';
      }
    }
    return 'invalid_input';
  }
  if (status === 401) return 'session_expired';
  if (status === 429) return 'rate_limited';
  return 'server_unreachable';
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
