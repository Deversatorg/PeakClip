import { useEffect, useState } from 'react';

// Тот же ключ читает legacy.js (storedDevMode), чтобы форма запуска открылась
// в том же режиме, в каком её оставили.
export const DEV_MODE_KEY = 'peakclip_dev_mode';

export function readDevMode() {
  try { return localStorage.getItem(DEV_MODE_KEY) === '1'; } catch { return false; }
}

/* Режим разработчика для тех, кому он нужен в React, а не в CSS: маршрутам
   лаборатории. Страницы обучения и сравнения живут вне Layout, переключателя
   на них нет, поэтому источник правды — хранилище, а событие держит значение
   в синхроне, когда переключают на главной. */
export function useDevMode() {
  const [on, setOn] = useState(readDevMode);
  useEffect(() => {
    const sync = (e) => setOn(e && e.detail ? !!e.detail.on : readDevMode());
    window.addEventListener('peakclip:devmode', sync);
    return () => window.removeEventListener('peakclip:devmode', sync);
  }, []);
  return on;
}
