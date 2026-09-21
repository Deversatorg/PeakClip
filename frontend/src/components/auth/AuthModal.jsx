import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { useI18n } from '../../useI18n';
import { useAccount } from '../../useAccount';
import { isValid, validate } from './validation';
import { errorText } from './messages';
import LoginPane from './LoginPane';
import SignupPane from './SignupPane';
import FrameTrace from './FrameTrace';
import './auth.css';

/* Окно входа и регистрации: один механизм на два состояния.

   Почему одно окно, а не два. Переход «нет аккаунта? зарегистрироваться» должен
   читаться как движение одного механизма, поэтому дорожки лежат рядом в ленте и
   переключение её сдвигает. Две независимые модалки дали бы мигание при
   подмене, рассинхрон высоты и две копии одной и той же разметки полей.

   Модальных окон в проекте раньше не было, поэтому весь скучный, но
   обязательный минимум сделан здесь один раз: ловушка фокуса, Esc, возврат
   фокуса туда, откуда окно открыли, блокировка прокрутки фона и inert на
   неактивной дорожке. В трёх частных местах это пришлось бы делать трижды и
   где-нибудь забыть.

   Высота едет за активной дорожкой: CSS не умеет анимировать auto, поэтому
   высота измеряется и кладётся в --pane-h. */

const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

const EMPTY_VALUES = {
  login: { email: '', password: '', remember: true },
  signup: { name: '', email: '', password: '', terms: false },
};

function focusablesIn(root) {
  return [...root.querySelectorAll(FOCUSABLE)].filter(
    // Неактивная дорожка помечена inert: её поля не должны попадать ни в
    // обход табом, ни в первый фокус.
    (node) => !node.disabled && !node.closest('[inert]') && node.offsetParent !== null,
  );
}

export default function AuthModal({ mode, onModeChange, onClose }) {
  const { t } = useI18n();
  const { pending, error, signIn, signUp, clearError } = useAccount();

  const [values, setValues] = useState(EMPTY_VALUES);
  const [touched, setTouched] = useState({ login: {}, signup: {} });
  const [submitted, setSubmitted] = useState({ login: false, signup: false });

  const windowRef = useRef(null);
  const loginRef = useRef(null);
  const signupRef = useRef(null);
  const paneRefs = { login: loginRef, signup: signupRef };
  const [paneHeight, setPaneHeight] = useState(null);

  const baseId = useId();
  const titleIds = { login: `${baseId}-login`, signup: `${baseId}-signup` };

  const current = values[mode];
  const errors = validate(mode, current);
  const visible = {};
  for (const [field, code] of Object.entries(errors)) {
    if (submitted[mode] || touched[mode][field]) visible[field] = code;
  }

  // Окно открылось поверх страницы: фон не должен прокручиваться под ним, Esc
  // должен закрывать, а фокус — вернуться на кнопку, которая окно вызвала.
  useEffect(() => {
    const opener = document.activeElement;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const onKeyDown = (event) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        onClose();
        return;
      }
      if (event.key !== 'Tab' || !windowRef.current) return;
      const items = focusablesIn(windowRef.current);
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      if (event.shiftKey && (active === first || !windowRef.current.contains(active))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener('keydown', onKeyDown, true);
    return () => {
      document.removeEventListener('keydown', onKeyDown, true);
      document.body.style.overflow = overflow;
      if (opener instanceof HTMLElement) opener.focus();
    };
  }, [onClose]);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    try {
      const params = new URLSearchParams(window.location.search);
      const invite = params.get('invite');
      const email = params.get('email');
      if (invite || email) {
        setValues((prev) => ({
          ...prev,
          signup: {
            ...prev.signup,
            ...(invite ? { inviteToken: invite } : {}),
            ...(email ? { email } : {}),
          },
        }));
        if (invite && mode !== 'signup') {
          onModeChange('signup');
        }
      }
    } catch {
      // Ignore URL parsing errors
    }
  }, []);

  // Первое поле активной дорожки — и при открытии, и после переключения: иначе
  // человек, пришедший с клавиатуры, оказывался бы в начале документа.
  useEffect(() => {
    const pane = paneRefs[mode].current;
    if (!pane) return;
    const first = focusablesIn(pane)[0];
    if (first) first.focus({ preventScroll: true });
  }, [mode]); // eslint-disable-line react-hooks/exhaustive-deps

  useLayoutEffect(() => {
    const pane = paneRefs[mode].current;
    if (!pane) return;
    const update = () => setPaneHeight(pane.offsetHeight);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(pane);
    return () => observer.disconnect();
  }, [mode]); // eslint-disable-line react-hooks/exhaustive-deps

  function change(field, value) {
    if (error) clearError();
    setValues((all) => ({ ...all, [mode]: { ...all[mode], [field]: value } }));
  }

  function blur(field) {
    setTouched((all) => ({ ...all, [mode]: { ...all[mode], [field]: true } }));
  }

  function switchMode(next) {
    if (error) clearError();
    onModeChange(next);
  }

  function submit(event) {
    event.preventDefault();
    setSubmitted((all) => ({ ...all, [mode]: true }));
    if (!isValid(errors)) {
      // Фокус на первое непринятое поле: список ошибок под полями бесполезен,
      // если курсор остался на кнопке.
      requestAnimationFrame(() => {
        const pane = paneRefs[mode].current;
        const invalid = pane && pane.querySelector('[aria-invalid="true"]');
        if (invalid) invalid.focus();
      });
      return;
    }
    const send = mode === 'signup' ? signUp : signIn;
    send(values[mode]).then((outcome) => {
      if (outcome.ok) onClose();
    });
  }

  const paneProps = {
    errors: visible,
    onChange: change,
    onBlur: blur,
    onSubmit: submit,
    pending,
    t,
  };

  return (
    <div
      className="auth"
      onMouseDown={(event) => {
        // Закрывает только клик по фону. Отпущенная за краем окна мышь после
        // выделения текста внутри — не клик по фону.
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="auth__win sketchy"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleIds[mode]}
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

        <div className="auth__rail" role="tablist" aria-label={t('auth_rail', 'Вход или регистрация')}>
          {['login', 'signup'].map((item) => (
            <button
              key={item}
              type="button"
              role="tab"
              aria-selected={mode === item}
              className={'auth__contact sketchy' + (mode === item ? ' is-on' : '')}
              onClick={() => switchMode(item)}
            >
              {item === 'login' ? t('auth_tab_login', 'Вход') : t('auth_tab_signup', 'Регистрация')}
            </button>
          ))}
        </div>

        {error ? (
          <p className="auth__banner" role="alert">{errorText(t, error)}</p>
        ) : null}

        <div className="auth__view" style={paneHeight ? { height: `${paneHeight}px` } : undefined}>
          <div className="auth__track" data-mode={mode}>
            <div ref={loginRef} inert={mode !== 'login'}>
              <LoginPane
                {...paneProps}
                values={values.login}
                titleId={titleIds.login}
                onSwitch={() => switchMode('signup')}
              />
            </div>
            <div ref={signupRef} inert={mode !== 'signup'}>
              <SignupPane
                {...paneProps}
                values={values.signup}
                titleId={titleIds.signup}
                onSwitch={() => switchMode('login')}
              />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
