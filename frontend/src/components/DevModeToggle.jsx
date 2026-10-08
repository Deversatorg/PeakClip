import { applyDevMode, useDevMode } from '../useDevMode';
import { useI18n } from '../useI18n';

/* Кнопка режима разработчика — в настройках профиля. В шапке режим теперь
   живёт в меню «язык и режим» (header/HeaderSettings.jsx): это не действие,
   которое нужно каждому на каждой странице, и место рядом с аккаунтом ему не
   по чину. Состояние у обоих переключателей общее (useDevMode.js).

   Режим открывает служебные настройки: проверочную формулу, AI-редактор,
   нарезку двумя способами, ручной пул кандидатов. */
export default function DevModeToggle() {
  const on = useDevMode();
  const { t } = useI18n();

  return (
    <button
      type="button"
      className={'devbtn' + (on ? ' is-on' : '')}
      aria-pressed={on}
      aria-label={t('hdr_dev_title', 'Режим разработчика')}
      title={on
        ? t('devbtn_title_on', 'Режим разработчика включён: видны служебные настройки для сравнения и отладки методов')
        : t('devbtn_title_off', 'Режим разработчика: показать служебные настройки для сравнения и отладки методов')}
      onClick={() => applyDevMode(!on)}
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
