import { useEffect, useState } from 'react';

// Тот же ключ читает legacy.js (storedDevMode), чтобы форма запуска открылась
// в том же режиме, в каком её оставили.
export const DEV_MODE_KEY = 'peakclip_dev_mode';

export function readDevMode() {
  try { return localStorage.getItem(DEV_MODE_KEY) === '1'; } catch { return false; }
}

/* Включить или выключить режим разработчика — одно место на весь интерфейс.

   Переключателей два: в меню «язык и режим» в шапке и в настройках профиля.
   Раньше каждый держал своё состояние, и после щелчка по одному второй
   показывал старое. Теперь оба только зовут эту функцию и слушают событие.

   Видимость служебных элементов — класс body.is-dev (CSS), а форме, которой
   нужно пересчитать выбранный метод, уходит событие peakclip:devmode. */
export function applyDevMode(on) {
  document.body.classList.toggle('is-dev', on);
  try { localStorage.setItem(DEV_MODE_KEY, on ? '1' : '0'); } catch { /* приватный режим */ }
  window.dispatchEvent(new CustomEvent('peakclip:devmode', { detail: { on } }));
}

/* Текущее значение режима — для всех, кому он нужен в React: переключателям
   и маршрутам лаборатории. Страницы обучения и сравнения живут вне Layout,
   поэтому источник правды — хранилище, а событие держит значение в синхроне. */
export function useDevMode() {
  const [on, setOn] = useState(readDevMode);
  useEffect(() => {
    const sync = (e) => setOn(e && e.detail ? !!e.detail.on : readDevMode());
    window.addEventListener('peakclip:devmode', sync);
    return () => window.removeEventListener('peakclip:devmode', sync);
  }, []);
  return on;
}
