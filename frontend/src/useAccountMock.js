import { useCallback, useEffect, useState } from 'react';
import { authOutcome } from './mocks/account';

/* Состояние «вошёл / гость» без сервера.

   Ключ в localStorage — как у режима разработчика (peakclip_dev_mode), и по той
   же причине: это состояние всего интерфейса, а не одной страницы. Пароль не
   хранится и никуда не отправляется — ни одного сетевого запроса в этой ветке
   кода нет вообще.

   Задержка перед ответом нужна не для правдоподобия: без неё состояния
   «отправляю» и «не получилось» промелькнули бы за один кадр, и проверить их
   вручную было бы нечем.

   Когда появится настоящий /api/auth, отсюда уходит authOutcome и задержка, а
   форма и её состояния остаются как есть. */

const ACCOUNT_KEY = 'peakclip_account_mock';
const ACCOUNT_EVENT = 'peakclip:account';
export const FAKE_DELAY_MS = 700;

function readAccount() {
  try {
    const raw = localStorage.getItem(ACCOUNT_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null; // приватный режим или испорченное значение
  }
}

function writeAccount(account) {
  try {
    if (account) localStorage.setItem(ACCOUNT_KEY, JSON.stringify(account));
    else localStorage.removeItem(ACCOUNT_KEY);
  } catch { /* приватный режим: состояние живёт до перезагрузки */ }
  // Шапка и страница профиля читают одно состояние разными хуками, поэтому об
  // изменении узнают через событие, а не через общий родитель: общего родителя
  // у них нет.
  window.dispatchEvent(new CustomEvent(ACCOUNT_EVENT, { detail: { account } }));
}

export function useAccountMock() {
  const [account, setAccount] = useState(readAccount);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    const onAccount = (event) => setAccount(event?.detail?.account ?? null);
    window.addEventListener(ACCOUNT_EVENT, onAccount);
    return () => window.removeEventListener(ACCOUNT_EVENT, onAccount);
  }, []);

  const submit = useCallback((mode, values) => {
    setPending(true);
    setError(null);
    return new Promise((resolve) => {
      setTimeout(() => {
        const outcome = authOutcome(mode, values);
        setPending(false);
        if (outcome.ok) {
          setAccount(outcome.account);
          writeAccount(outcome.account);
        } else {
          setError(outcome.error);
        }
        resolve(outcome);
      }, FAKE_DELAY_MS);
    });
  }, []);

  const signIn = useCallback((values) => submit('login', values), [submit]);
  const signUp = useCallback((values) => submit('signup', values), [submit]);

  const signOut = useCallback(() => {
    setAccount(null);
    setError(null);
    writeAccount(null);
  }, []);

  const clearError = useCallback(() => setError(null), []);

  return { account, pending, error, signIn, signUp, signOut, clearError };
}
