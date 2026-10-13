import { useCallback, useEffect, useState } from 'react';
import { requestResend } from './resendMail';
import { createAccountLoader, retryAccountUntilResolved } from './accountLoader';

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
const accountLoader = createAccountLoader((...args) => fetch(...args), (account) => {
  window.dispatchEvent(new CustomEvent(ACCOUNT_EVENT, { detail: { account } }));
});

async function readError(response) {
  try {
    const body = await response.json();
    const detail = body && body.detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      // FastAPI returns structured 422 errors. A reserved email domain, for
      // example, passes the deliberately simple browser check but fails on
      // the server; that is an input error, not a network outage.
      if (detail.some((item) => item?.loc?.at(-1) === 'email')) return 'email_malformed';
      return 'invalid_input';
    }
  } catch { /* ответ без тела или не JSON */ }
  return 'server_unreachable';
}

async function post(path, body, { timeoutMs } = {}) {
  let response;
  const controller = timeoutMs ? new AbortController() : null;
  const timeout = timeoutMs
    ? window.setTimeout(() => controller.abort(), timeoutMs)
    : null;
  try {
    response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body ?? {}),
      ...(controller ? { signal: controller.signal } : {}),
    });
  } catch {
    // Сети нет вовсе — это не ошибка ввода, и текст у неё свой.
    return { ok: false, error: 'server_unreachable' };
  } finally {
    if (timeout !== null) window.clearTimeout(timeout);
  }
  if (!response.ok) return { ok: false, error: await readError(response) };
  if (response.status === 204) return { ok: true, account: null };
  return { ok: true, account: await response.json() };
}

export const loadAccount = accountLoader.loadAccount;

/* Перечитать аккаунт с сервера. Нужно там, где состояние меняет не эта
   вкладка: подтверждение адреса по ссылке из письма, например. */
export const refreshAccount = accountLoader.refreshAccount;

export function useAccount() {
  const [account, setAccount] = useState(accountLoader.getAccount());
  // false — «сервер ещё не ответил». Пока так, интерфейс не показывает ни
  // кнопку «Войти», ни экран гостя: иначе у вошедшего человека они мигают на
  // каждой загрузке страницы.
  const [ready, setReady] = useState(accountLoader.isLoaded());
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    let alive = true;
    let retry = null;
    const cancelRetry = () => {
      retry?.cancel();
      retry = null;
    };
    const ensureRetry = () => {
      if (!retry && !accountLoader.isLoaded()) {
        retry = retryAccountUntilResolved(accountLoader);
      }
    };
    loadAccount().then((value) => {
      if (!alive) return;
      setAccount(value);
      const resolved = accountLoader.isLoaded();
      setReady(resolved);
      if (resolved) cancelRetry();
      else ensureRetry();
    });
    const onAccount = (event) => {
      setAccount(event?.detail?.account ?? null);
      setReady(true);
      cancelRetry();
    };
    const retryUnresolved = () => {
      if (!accountLoader.isLoaded()) {
        ensureRetry();
        void retry?.retryNow();
      }
    };
    // Start recovery immediately: the first /me request may have failed while
    // the browser stays focused, so no focus/online event is guaranteed.
    ensureRetry();
    window.addEventListener(ACCOUNT_EVENT, onAccount);
    window.addEventListener('online', retryUnresolved);
    window.addEventListener('focus', retryUnresolved);
    return () => {
      alive = false;
      window.removeEventListener(ACCOUNT_EVENT, onAccount);
      window.removeEventListener('online', retryUnresolved);
      window.removeEventListener('focus', retryUnresolved);
      cancelRetry();
    };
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
      accountLoader.publish(outcome.account);
    }
    return outcome;
  }, []);

  const signIn = useCallback((values) => submit('/api/auth/login', {
    email: String(values.email ?? '').trim(),
    password: String(values.password ?? ''),
    remember: values.remember !== false,
  }), [submit]);

  const signUp = useCallback((values) => submit('/api/auth/signup', {
    name: String(values.name ?? '').trim(),
    email: String(values.email ?? '').trim(),
    password: String(values.password ?? ''),
    terms: Boolean(values.terms),
    ...(values.termsVersion ? { terms_version: String(values.termsVersion) } : {}),
    ...(values.invite_token || values.inviteToken ? { invite_token: String(values.invite_token || values.inviteToken).trim() } : {}),
  }), [submit]);

  const signOut = useCallback(async () => {
    setError(null);
    setPending(true);
    const outcome = await post('/api/auth/logout', undefined, { timeoutMs: 8000 });
    setPending(false);
    if (!outcome.ok) {
      setError(outcome.error);
      return outcome;
    }
    setAccount(null);
    accountLoader.publish(null);
    return outcome;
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
      accountLoader.publish(null);
    }
    return outcome;
  }, [submit]);

  const clearError = useCallback(() => setError(null), []);

  return { account, ready, pending, error, signIn, signUp, signOut,
           resendVerification, changePassword, deleteAccount, clearError };
}
