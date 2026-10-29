import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { useI18n } from '../../useI18n';
import { useAccount } from '../../useAccount';
import { useGoogleAuth } from '../../useLab';
import { isValid, validate } from './validation';
import { errorText } from './messages';
import { readInviteLink } from './inviteLink';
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

/* Куда вернуть человека после входа через Google. Окно входа живёт и по
   собственным адресам /login и /signup — туда возвращать незачем, сервер это
   тоже отсекает (auth/google.safe_next). */
function googleStartUrl() {
  const { pathname, search } = window.location;
  const here = ['/login', '/signup'].includes(pathname) ? '/' : pathname + search;
  return `/api/auth/google/start?next=${encodeURIComponent(here)}`;
}

/* Ошибка, с которой вход через Google вернул на окно входа (/login?auth_error=…).
   Чтение отдельно от уборки адреса: чтение идёт в инициализаторе useState, а
   его строгий режим React вызывает дважды — будь оно с побочным эффектом,
   второй вызов уже не нашёл бы кода. */
function readRedirectError() {
  return new URLSearchParams(window.location.search).get('auth_error');
}

// Убрать код из адреса: иначе обновление страницы показывало бы ошибку снова,
// а ссылка на окно входа носила бы её с собой.
function dropRedirectError() {
  const params = new URLSearchParams(window.location.search);
  if (!params.has('auth_error')) return;
  params.delete('auth_error');
  const rest = params.toString();
  window.history.replaceState(window.history.state, '',
    window.location.pathname + (rest ? `?${rest}` : '') + window.location.hash);
}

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
  const google = useGoogleAuth();
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const [redirectError, setRedirectError] = useState(readRedirectError);
  const shownError = error || redirectError;
  useEffect(dropRedirectError, []);

  const [values, setValues] = useState(EMPTY_VALUES);
  const [touched, setTouched] = useState({ login: {}, signup: {} });
  const [submitted, setSubmitted] = useState({ login: false, signup: false });
  const [legal, setLegal] = useState({ status: 'loading' });

  const loadLegal = useCallback(async () => {
    try {
      const response = await fetch('/api/auth/legal', { cache: 'no-store' });
      if (!response.ok) throw new Error('legal_unavailable');
      const data = await response.json();
      if (typeof data?.published !== 'boolean'
          || (data.published && (!data.termsVersion || !data.termsUrl || !data.privacyUrl))) {
        throw new Error('legal_unavailable');
      }
      setLegal({ ...data, status: 'ready' });
    } catch {
      setLegal({ status: 'error' });
    }
  }, []);
  useEffect(() => { loadLegal(); }, [loadLegal]);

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
    const consumeInvite = () => {
      try {
        const link = readInviteLink(window.location.href);
        if (link) {
          const { invite, email, cleanUrl } = link;
          window.history.replaceState(window.history.state, '', cleanUrl);
          setValues((prev) => ({
            ...prev,
            signup: {
              ...prev.signup,
              ...(invite ? { inviteToken: invite } : {}),
              ...(email ? { email } : {}),
            },
          }));
          if (invite && mode !== 'signup') onModeChange('signup');
        }
      } catch {
        // Ignore URL parsing errors
      }
    };
    consumeInvite();
    // Ссылка на другой инвайт может открыться в той же вкладке. При смене
    // только fragment браузер не размонтирует форму.
    window.addEventListener('hashchange', consumeInvite);
    window.addEventListener('popstate', consumeInvite);
    return () => {
      window.removeEventListener('hashchange', consumeInvite);
      window.removeEventListener('popstate', consumeInvite);
    };
  }, [mode, onModeChange]);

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
    if (redirectError) setRedirectError(null);
    setValues((all) => ({ ...all, [mode]: { ...all[mode], [field]: value } }));
  }

  function blur(field) {
    setTouched((all) => ({ ...all, [mode]: { ...all[mode], [field]: true } }));
  }

  function switchMode(next) {
    if (error) clearError();
    if (redirectError) setRedirectError(null);
    onModeChange(next);
  }

  function submit(event) {
    event.preventDefault();
    if (mode === 'signup' && legal.status !== 'ready') return;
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
    const submittedValues = mode === 'signup'
      ? { ...values.signup, termsVersion: legal.published ? legal.termsVersion : null }
      : values.login;
    send(submittedValues).then((outcome) => {
      if (!mounted.current || outcome.stale) return;
      if (outcome.ok) onClose();
      else if (outcome.error === 'terms_outdated') {
        setValues((all) => ({ ...all, signup: { ...all.signup, terms: false } }));
        setLegal({ status: 'loading' });
        loadLegal();
      }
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

        {shownError ? (
          <p className="auth__banner" role="alert">
            {errorText(t, shownError) || t('auth_err_server', 'Сервер аккаунтов не ответил. Попробуйте ещё раз')}
          </p>
        ) : null}

        {/* В пилоте Google оставлен только на входе: новый аккаунт создаётся
            по приглашению и после принятия опубликованных условий. */}
        {google && mode === 'login' ? (
          <div className="auth__alt">
            <a className="auth__google" href={googleStartUrl()}>
              <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
                <path fill="#4285F4" d="M17.64 9.2c0-.64-.06-1.25-.16-1.84H9v3.48h4.84a4.14 4.14 0 0 1-1.8 2.72v2.26h2.92c1.7-1.57 2.68-3.88 2.68-6.62z"/>
                <path fill="#34A853" d="M9 18c2.43 0 4.47-.8 5.96-2.18l-2.92-2.26c-.8.54-1.84.86-3.04.86-2.34 0-4.32-1.58-5.03-3.7H.96v2.33A9 9 0 0 0 9 18z"/>
                <path fill="#FBBC05" d="M3.97 10.72A5.4 5.4 0 0 1 3.68 9c0-.6.1-1.18.29-1.72V4.95H.96A9 9 0 0 0 0 9c0 1.45.35 2.83.96 4.05l3.01-2.33z"/>
                <path fill="#EA4335" d="M9 3.58c1.32 0 2.5.45 3.44 1.35l2.58-2.58A9 9 0 0 0 .96 4.95l3.01 2.33C4.68 5.16 6.66 3.58 9 3.58z"/>
              </svg>
              <span>{t('auth_google', 'Продолжить с Google')}</span>
            </a>
            <p className="auth__alt-note">
              {t('auth_google_pilot_note', 'Первый вход в пилот — по приглашению и через регистрацию. Google доступен для существующего аккаунта.')}
            </p>
            <p className="auth__or" aria-hidden="true"><span>{t('auth_or', 'или')}</span></p>
          </div>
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
                legal={legal}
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
