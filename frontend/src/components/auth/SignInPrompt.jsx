import { useEffect, useId, useRef } from 'react';
import { useI18n } from '../../useI18n';
import FrameTrace from './FrameTrace';
import './auth.css';

/* «Чтобы нарезать, войдите» — окно, которое встречает гостя на кнопке запуска.

   Раньше гость нажимал «Нарезать», сервер отвечал отказом, и под формой
   появлялась строка с кодом ошибки — или не появлялось ничего понятного.
   Человек не узнавал главного: что нарезка работает только с аккаунтом.

   Окно — тот же слой, что и окно входа (auth.css): матовый фон, карандашная
   рамка, обводка при открытии. Это ступенька перед ним, и оно не должно
   выглядеть чужим. Кнопки не ведут на отдельную страницу — они открывают то
   же окно входа на нужной дорожке, а ссылка в поле формы остаётся на месте.

   Обязательный минимум модального окна — как в AuthModal: фокус внутри,
   Esc и клик по фону закрывают, фокус возвращается на кнопку запуска, фон не
   прокручивается. */

const FOCUSABLE = 'button, [href], [tabindex]:not([tabindex="-1"])';

export default function SignInPrompt({ onChoose, onClose, reason = 'launch' }) {
  const { t } = useI18n();
  const windowRef = useRef(null);
  const primaryRef = useRef(null);
  const titleId = useId();
  const textId = useId();

  useEffect(() => {
    const opener = document.activeElement;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    primaryRef.current?.focus({ preventScroll: true });

    const onKeyDown = (event) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        onClose();
        return;
      }
      if (event.key !== 'Tab' || !windowRef.current) return;
      const items = [...windowRef.current.querySelectorAll(FOCUSABLE)];
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener('keydown', onKeyDown, true);
    return () => {
      document.removeEventListener('keydown', onKeyDown, true);
      document.body.style.overflow = overflow;
      // Фокус — туда, откуда окно открыли. Если следом откроется окно входа,
      // оно запомнит эту же кнопку и вернёт фокус на неё, когда закроется.
      if (opener instanceof HTMLElement) opener.focus({ preventScroll: true });
    };
  }, [onClose]);

  return (
    <div
      className="auth auth--sheet"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="auth__win sketchy gate"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={textId}
        ref={windowRef}
      >
        <FrameTrace />

        <button
          type="button"
          className="auth__close"
          onClick={onClose}
          aria-label={t('auth_close', 'Закрыть')}
        >
          <svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor"
               strokeWidth="2" strokeLinecap="round" aria-hidden="true">
            <path d="M3.5 3.2L14.6 14.8" />
            <path d="M14.7 3.4L3.3 14.6" />
          </svg>
        </button>

        {/* Картинка: лента записи, по которой ходят ножницы нарезки и
            останавливаются у замка. Украшение — смысл целиком в тексте ниже,
            поэтому от чтения с экрана она скрыта. */}
        <div className="gate__art" aria-hidden="true">
          <div className="gate__strip">
            <i /><i /><i /><i /><i />
          </div>
          <span className="gate__cut" />
          <span className="gate__lock">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
                 strokeLinecap="round" strokeLinejoin="round">
              <rect x="5" y="11" width="14" height="10" rx="1.5" />
              <path d="M8 11V8a4 4 0 0 1 8 0v3" />
            </svg>
          </span>
        </div>

        <div className="gate__body">
          <span className="eyebrow eyebrow--data">{reason === 'download'
            ? t('download_gate_eyebrow', 'Сессия')
            : t('gate_eyebrow', 'Нарезка')}</span>
          <h2 className="auth__title gate__title" id={titleId}>
            {reason === 'download'
            ? t('download_gate_title', 'Сессия закончилась — войдите, чтобы продолжить скачивание')
              : t('gate_title', 'Войдите, чтобы нарезать клипы')}
          </h2>
          <p className="auth__lede" id={textId}>
            {reason === 'download'
              ? t('download_gate_text', 'Войдите снова, чтобы скачать файл.')
              : t('gate_text',
                'Нарезка идёт на сервере и привязана к аккаунту: в нём хранятся готовые клипы, '
                + 'история прогонов и остаток минут. Ссылка в форме никуда не денется — после '
                + 'входа нажмите «Нарезать» ещё раз.')}
          </p>

          <div className="gate__actions">
            <button type="button" className="btn" ref={primaryRef}
                    onClick={() => onChoose('login')}>
              {t('acct_enter', 'Войти')}
            </button>
            {reason !== 'download' ? (
              <button type="button" className="btn btn--ghost" onClick={() => onChoose('signup')}>
                {t('acct_signup', 'Создать аккаунт')}
              </button>
            ) : null}
          </div>
          {reason !== 'download' ? (
            <p className="gate__note">
              {t('gate_note', 'Аккаунт бесплатный: нужен только адрес почты. После регистрации '
                + 'подтвердите его по ссылке из письма.')}
            </p>
          ) : null}
        </div>
      </div>
    </div>
  );
}
