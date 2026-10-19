import { useCallback, useEffect, useState } from 'react';
import { requestResend } from './resendMail';
import { responseErrorCode } from './components/auth/messages';

/* Состояние «вошёл / гость» — теперь с сервером.

   Пришло на смену useAccountMock, и намеренно с теми же именами методов:
   signIn, signUp, signOut, pending, error, clearError. Формы, их состояния и
   тексты ошибок не переписывались — менялся только источник ответа. Так и было
   задумано, когда экраны делались на моке.

   Ошибки приходят кодами (email_taken, credentials_invalid, rate_limited...),
   а текст к ним подбирает components/auth/messages.js. Сервер про язык
   интерфейса ничего не знает и знать не должен.

   Куки сессии ставит сервер: они httpOnly, поэтому здесь их не видно и трогать
   их нельзя. Отсюда и устройство: состояние — это ответ /api/auth/me, а не
   что-то, что хранится в браузере. */

const ACCOUNT_EVENT = 'peakclip:account';

/* Один запрос на страницу: шапка, профиль и окно входа спрашивают вместе.

   `loaded` отделяет «сервер ещё не ответил» от «ответил, что гость». Без него
   запомненный промис возвращал бы свой давний ответ каждому новому
   компоненту: человек входил в модалке, шёл в профиль, тот монтировался,
   получал прежний null и показывал вошедшему экран гостя. */
let firstLoad = null;
let loaded = false;
let cached = null;

async function readError(response) {
  // Ответ без тела или не JSON — тоже ответ: код решает статус.
  const body = await response.json().catch(() => null);
  return responseErrorCode(response.status, body);
}

async function post(path, body) {
  let response;
  try {
    response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body ?? {}),
    });
  } catch {
    // Сети нет вовсе — это не ошибка ввода, и текст у неё свой.
    return { ok: false, error: 'server_unreachable' };
  }
  if (!response.ok) return { ok: false, error: await readError(response) };
  if (response.status === 204) return { ok: true, account: null };
  return { ok: true, account: await response.json() };
}

function publish(account) {
  cached = account;
  loaded = true;
  window.dispatchEvent(new CustomEvent(ACCOUNT_EVENT, { detail: { account } }));
}

export function loadAccount() {
  // Уже знаем — отвечаем тем, что есть сейчас, а не тем, что было при первом
  // запросе: между ними человек мог войти или выйти.
  if (loaded) return Promise.resolve(cached);
  if (!firstLoad) {
    firstLoad = fetch('/api/auth/me')
      .then((response) => (response.ok ? response.json() : null))
      .catch(() => null)
      .then((account) => { cached = account; loaded = true; return cached; });
  }
  // Даже пока первый запрос в пути, отвечаем актуальным значением: вход мог
  // случиться раньше, чем он вернётся.
  return firstLoad.then(() => cached);
}

/* Письмо со ссылкой на новый пароль. Сервер отвечает 204 и на адрес без
   аккаунта (см. app/api/routers/auth.py), поэтому успех здесь значит «если
   аккаунт есть, письмо ушло», а не «аккаунт есть». */
export function requestPasswordReset(email) {
  return post('/api/auth/password/forgot', { email: String(email ?? '').trim() });
}

/* Перечитать аккаунт с сервера. Нужно там, где состояние меняет не эта
   вкладка: подтверждение адреса по ссылке из письма, например. */
export async function refreshAccount() {
  try {
    const response = await fetch('/api/auth/me');
    publish(response.ok ? await response.json() : null);
  } catch {
    // Сети нет — оставляем то, что было: гасить профиль из-за обрыва связи
    // хуже, чем показать чуть устаревшие данные.
  }
  return cached;
}

export function useAccount() {
  const [account, setAccount] = useState(cached);
  // false — «сервер ещё не ответил». Пока так, интерфейс не показывает ни
  // кнопку «Войти», ни экран гостя: иначе у вошедшего человека они мигают на
  // каждой загрузке страницы.
  const [ready, setReady] = useState(loaded);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    let alive = true;
    loadAccount().then((value) => {
      if (!alive) return;
      setAccount(value);
      setReady(true);
    });
    const onAccount = (event) => setAccount(event?.detail?.account ?? null);
    window.addEventListener(ACCOUNT_EVENT, onAccount);
    return () => { alive = false; window.removeEventListener(ACCOUNT_EVENT, onAccount); };
  }, []);

  /* `adopt` — «ответ содержит аккаунт, примени его как новое состояние».
     Для входа и регистрации это так, а вот смена пароля отвечает 204 без
     тела: без флага она обнулила бы состояние и выкинула человека из
     профиля, ничего при этом не сломав на сервере. */
  const submit = useCallback(async (path, body, { adopt = true } = {}) => {
    setPending(true);
    setError(null);
    const outcome = await post(path, body);
    setPending(false);
    if (!outcome.ok) {
      setError(outcome.error);
    } else if (adopt) {
      setAccount(outcome.account);
      publish(outcome.account);
    }
    return outcome;
  }, []);

  const signIn = useCallback((values) => submit('/api/auth/login', {
    email: String(values.email ?? '').trim(),
    password: String(values.password ?? ''),
    // Галочка «Запомнить меня»: без неё сервер ставит куку до закрытия браузера.
    remember: values.remember !== false,
  }), [submit]);

  const signUp = useCallback((values) => submit('/api/auth/signup', {
    name: String(values.name ?? '').trim(),
    email: String(values.email ?? '').trim(),
    password: String(values.password ?? ''),
    terms: Boolean(values.terms),
    ...(values.invite_token || values.inviteToken ? { invite_token: String(values.invite_token || values.inviteToken).trim() } : {}),
  }), [submit]);

  const signOut = useCallback(async () => {
    await post('/api/auth/logout');
    // Даже если запрос не дошёл, в браузере человек вышел: куки гасит сервер,
    // а состояние здесь обязано перестать показывать чужой профиль.
    setAccount(null);
    setError(null);
    publish(null);
  }, []);

  // Сам запрос и толкование ответа — в resendMail.js: ими пользуется и форма
  // запуска в legacy.js, где React нет, а говорить они обязаны одинаково.
  const resendVerification = useCallback(() => requestResend(), []);

  const changePassword = useCallback((current, next) => submit(
    '/api/auth/password/change',
    { current_password: current, new_password: next },
    { adopt: false }), [submit]);

  /* Удаление аккаунта. Сервер уже погасил куку и отозвал сессии, поэтому
     состояние гасим здесь руками: показывать профиль дальше нечему. */
  const deleteAccount = useCallback(async (password) => {
    const outcome = await submit('/api/auth/account/delete', { password },
                                 { adopt: false });
    if (outcome.ok) {
      setAccount(null);
      publish(null);
    }
    return outcome;
  }, [submit]);

  const clearError = useCallback(() => setError(null), []);

  return { account, ready, pending, error, signIn, signUp, signOut,
           resendVerification, changePassword, deleteAccount, clearError };
}
