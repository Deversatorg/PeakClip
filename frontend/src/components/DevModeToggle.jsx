import { useEffect, useState } from 'react';

// Тот же ключ читает legacy.js (storedDevMode), чтобы форма запуска открылась
// в том же режиме, в каком её оставили.
const DEV_MODE_KEY = 'peakclip_dev_mode';

function readDevMode() {
  try { return localStorage.getItem(DEV_MODE_KEY) === '1'; } catch { return false; }
}

/* Режим разработчика открывает служебные настройки: проверочную формулу,
   AI-редактор, нарезку двумя способами, ручной пул кандидатов. Переключатель
   живёт в шапке, а не в форме: это режим всего интерфейса, а не параметр
   одного запуска. Видимость служебных элементов — класс body.is-dev (CSS),
   а форме, которой нужно пересчитать выбранный метод, уходит событие
   peakclip:devmode. */
export default function DevModeToggle() {
  const [on, setOn] = useState(readDevMode);

  useEffect(() => {
    document.body.classList.toggle('is-dev', on);
    try { localStorage.setItem(DEV_MODE_KEY, on ? '1' : '0'); } catch { /* приватный режим */ }
    window.dispatchEvent(new CustomEvent('peakclip:devmode', { detail: { on } }));
  }, [on]);

  return (
    <button
      type="button"
      className={'devbtn' + (on ? ' is-on' : '')}
      aria-pressed={on}
      aria-label="Режим разработчика"
      title={on
        ? 'Режим разработчика включён: видны служебные настройки для сравнения и отладки методов'
        : 'Режим разработчика: показать служебные настройки для сравнения и отладки методов'}
      onClick={() => setOn(v => !v)}
    >
      <svg className="devbtn__ico" viewBox="0 0 16 16" fill="none" stroke="currentColor"
           strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path className="devbtn__l" d="M5.5 4L1.5 8l4 4" />
        <path className="devbtn__s" d="M9.3 2.8L6.7 13.2" />
        <path className="devbtn__r" d="M10.5 4l4 4-4 4" />
      </svg>
      <span className="devbtn__txt" aria-hidden="true">DEV</span>
      <span className="devbtn__led" aria-hidden="true"></span>
    </button>
  );
}
