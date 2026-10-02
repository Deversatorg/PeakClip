import { useEffect, useState } from 'react';

/* Что умеет эта сборка сервера: есть ли лаборатория и есть ли аккаунты.

   Сервер отвечает на оба вопроса полями `lab` и `auth` в /api/health, и
   спрашивать надо именно его:

   * лаборатории (обучение, слепое сравнение) в публичной сборке нет вообще —
     её маршруты не подключены (PEAKCLIP_LAB);
   * аккаунтов нет, когда не настроена база: приложение работает как локальный
     инструмент на одного человека, и кнопка «Войти» вела бы в отказ.

   Показывать раздел, которому некуда ходить, — значит обещать его и отдать
   пустой экран с ошибкой в консоли.

   Запрос один на всю страницу: обещание живёт в модуле, поэтому шапка,
   маршрутизатор и окно входа спрашивают вместе, а не трижды. Сервер не
   ответил — считаем, что ничего этого нет: пропавший раздел разработчик
   заметит сразу, а лишний раздел у постороннего человека не заметит никто. */
let pending = null;

function fetchHealth() {
  if (!pending) {
    pending = fetch('/api/health')
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => ({ lab: data?.lab === true, auth: data?.auth === true,
                         google: data?.google === true }))
      .catch(() => ({ lab: false, auth: false, google: false }));
  }
  return pending;
}

function useHealthFlag(name) {
  // null — «ещё не знаем»: до ответа сервера ничего не рисуется, чтобы оно не
  // мигало и не исчезало на глазах.
  const [value, setValue] = useState(null);

  useEffect(() => {
    let alive = true;
    fetchHealth().then((flags) => { if (alive) setValue(flags[name]); });
    return () => { alive = false; };
  }, [name]);

  return value;
}

export function useLab() {
  return useHealthFlag('lab');
}

export function useAuthEnabled() {
  return useHealthFlag('auth');
}

// Настроен ли на сервере вход через Google. Без ключей клиента кнопки нет:
// она увела бы человека в Google и вернула с отказом.
export function useGoogleAuth() {
  return useHealthFlag('google');
}
