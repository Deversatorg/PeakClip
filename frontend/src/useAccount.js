import { useCallback, useEffect, useRef, useState } from 'react';
import { requestResend } from './resendMail';
import { responseErrorCode } from './components/auth/messages';
import { createAccountLoader, retryAccountUntilResolved } from './accountLoader';
import { createAuthMutationQueue } from './authMutationQueue';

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
const SESSION_CHANGE_KEY = 'peakclip:session-change';

/* Один запрос на страницу: шапка, профиль и окно входа спрашивают вместе.

   `loaded` отделяет «сервер ещё не ответил» от «ответил, что гость». Без него
   запомненный промис возвращал бы свой давний ответ каждому новому
   компоненту: человек входил в модалке, шёл в профиль, тот монтировался,
   получал прежний null и показывал вошедшему экран гостя. */
const accountLoader = createAccountLoader((...args) => fetch(...args), (account) => {
  window.dispatchEvent(new CustomEvent(ACCOUNT_EVENT, { detail: { account } }));
});
const authMutations = createAuthMutationQueue(window.navigator.locks);

function readSessionChange() {
  try { return window.localStorage.getItem(SESSION_CHANGE_KEY); }
  catch { return null; }
}

let seenSessionChange = readSessionChange();

function announceSessionChange() {
  const marker = `${Date.now()}:${Math.random()}`;
  seenSessionChange = marker;
  try { window.localStorage.setItem(SESSION_CHANGE_KEY, marker); }
  catch { /* Focus still rechecks /me when storage is unavailable. */ }
}

function acceptSessionChange(marker) {
  if (marker === seenSessionChange) return;
  seenSessionChange = marker;
  // Cookies are shared across tabs. Remove the old identity immediately, then
  // ask the server which account owns the current cookie.
  accountLoader.publish(null);
  void accountLoader.refreshAccount();
}

window.addEventListener('storage', (event) => {
  if (event.key === SESSION_CHANGE_KEY) acceptSessionChange(event.newValue);
});
window.addEventListener('focus', () => {
  const marker = readSessionChange();
  if (marker !== seenSessionChange) acceptSessionChange(marker);
  else if (accountLoader.isLoaded()) void accountLoader.refreshAccount();
});

async function readError(response) {
  // Ответ без тела или не JSON — тоже ответ: код решает статус.
  const body = await response.json().catch(() => null);
  return responseErrorCode(response.status, body);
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
  try {
    return { ok: true, account: await response.json() };
  } catch {
    return { ok: false, error: 'server_unreachable' };
  }
}

/* Письмо со ссылкой на новый пароль. Сервер отвечает 204 и на адрес без
   аккаунта (см. app/api/routers/auth.py), поэтому успех здесь значит «если
   аккаунт есть, письмо ушло», а не «аккаунт есть». */
export function requestPasswordReset(email) {
  return post('/api/auth/password/forgot', { email: String(email ?? '').trim() });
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
  const submitRevision = useRef(0);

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
  const submit = useCallback(async (path, body, {
    adopt = true, sessionMutation = false, timeoutMs,
  } = {}) => {
    const revision = ++submitRevision.current;
    setPending(true);
    setError(null);
    const outcome = sessionMutation
      ? await authMutations.run(async () => {
        const result = await post(path, body, { timeoutMs: timeoutMs ?? 30000 });
        if (result.ok) {
          accountLoader.publish(adopt ? result.account : null);
          announceSessionChange();
        }
        return result;
      })
      : await post(path, body, { timeoutMs });
    if (revision === submitRevision.current) {
      setPending(false);
      if (!outcome.stale) {
        if (!outcome.ok) setError(outcome.error);
        else if (adopt && !sessionMutation) accountLoader.publish(outcome.account);
      }
    }
    // A superseded modal must not close or show an error for its old request.
    return outcome.stale ? { ok: false, stale: true } : outcome;
  }, []);

  const signIn = useCallback((values) => submit('/api/auth/login', {
    email: String(values.email ?? '').trim(),
    password: String(values.password ?? ''),
    // Галочка «Запомнить меня»: без неё сервер ставит куку до закрытия браузера.
    remember: values.remember !== false,
  }, { sessionMutation: true }), [submit]);

  const signUp = useCallback((values) => submit('/api/auth/signup', {
    name: String(values.name ?? '').trim(),
    email: String(values.email ?? '').trim(),
    password: String(values.password ?? ''),
    terms: Boolean(values.terms),
    ...(values.termsVersion ? { terms_version: String(values.termsVersion) } : {}),
    ...(values.invite_token || values.inviteToken ? { invite_token: String(values.invite_token || values.inviteToken).trim() } : {}),
  }, { sessionMutation: true }), [submit]);

  const signOut = useCallback(() => submit('/api/auth/logout', undefined,
    { adopt: false, sessionMutation: true, timeoutMs: 8000 }), [submit]);

  // Сам запрос и толкование ответа — в resendMail.js: ими пользуется и форма
  // запуска в legacy.js, где React нет, а говорить они обязаны одинаково.
  const resendVerification = useCallback(() => requestResend(), []);

  const changePassword = useCallback((current, next) => submit(
    '/api/auth/password/change',
    { current_password: current, new_password: next },
    { adopt: false }), [submit]);

  /* Удаление аккаунта меняет ту же сессию, что вход и выход. После ответа
     сервера очередь публикует гостя для всех частей интерфейса. */
  const deleteAccount = useCallback((password) => submit(
    '/api/auth/account/delete', { password },
    { adopt: false, sessionMutation: true, timeoutMs: 60000 }), [submit]);

  const clearError = useCallback(() => setError(null), []);

  return { account, ready, pending, error, signIn, signUp, signOut,
           resendVerification, changePassword, deleteAccount, clearError };
}
