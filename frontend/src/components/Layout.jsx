import { Outlet, Link, useLocation, useNavigate } from 'react-router-dom';
import { useEffect, useRef, useState } from 'react';
import Footer from './Footer';
import AccountChip from './auth/AccountChip';
import HeaderSettings from './header/HeaderSettings';
import TopNav from './header/TopNav';
import './header/header.css';
import AuthModal from './auth/AuthModal';
import { OPEN_AUTH_EVENT } from './auth/openAuth';
import SignInPrompt from './auth/SignInPrompt';
import VerifyEmailNotice from './auth/VerifyEmailNotice';
import ActiveJobNotice from './ActiveJobNotice';
import { useAuthEnabled, useLab } from '../useLab';
import { useSectionSpy } from '../useSectionSpy';
import { useI18n } from '../useI18n';

/* Окно входа живёт здесь, а не на странице: его открывают из шапки, и оно
   должно переживать переход между разделами. Прямые ссылки /login и /signup
   открывают то же окно поверх главной — так у входа есть адрес, но нет
   отдельной пустой страницы, которую пришлось бы содержать. */
const ROUTE_MODE = { '/login': 'login', '/signup': 'signup' };
const MODE_ROUTE = { login: '/login', signup: '/signup' };

// Пути, на которых нарисована главная (вход и регистрация — это она же с
// открытым окном), и её разделы, на которые ведут ссылки шапки.
const LANDING_PATHS = ['/', '/login', '/signup'];
const LANDING_SECTIONS = ['how', 'shorts'];

export default function Layout() {
  const location = useLocation();
  const navigate = useNavigate();
  const routeMode = ROUTE_MODE[location.pathname] || null;
  const [openedMode, setOpenedMode] = useState(null);
  const authEnabled = useAuthEnabled();
  // Без аккаунтов (локальный инструмент, authEnabled === false) окна входа
  // нет: по адресу /login оно открывалось и упиралось в «сервер не ответил»
  // — база не настроена, входить некуда. /login и /signup там — просто главная.
  const authMode = authEnabled === false ? null : (openedMode || routeMode);
  // «Чтобы нарезать, войдите»: его зовёт форма запуска (legacy.js) событием,
  // потому что сама она живёт вне React.
  const [gateReason, setGateReason] = useState(null);
  useEffect(() => {
    const open = (event) => setGateReason(event?.detail?.reason === 'download' ? 'download' : 'launch');
    window.addEventListener('peakclip:need-account', open);
    return () => window.removeEventListener('peakclip:need-account', open);
  }, []);
  // Окно входа на месте — с заглушек профиля и истории (openAuth.js).
  useEffect(() => {
    const open = (event) => {
      setGateOpen(false);
      setOpenedMode(event?.detail?.mode === 'signup' ? 'signup' : 'login');
    };
    window.addEventListener(OPEN_AUTH_EVENT, open);
    return () => window.removeEventListener(OPEN_AUTH_EVENT, open);
  }, []);
  const lab = useLab();
  const onLanding = LANDING_PATHS.includes(location.pathname);
  const section = useSectionSpy(LANDING_SECTIONS, onLanding);

  // Переход к разделу главной. Ссылка шапки меняет адрес без перезагрузки, а
  // смена адреса через history сама к якорю не прокручивает — это делает этот
  // эффект. Он же доводит до места, когда главная открыта по ссылке с якорем
  // с другой страницы: при загрузке браузер ищет якорь раньше, чем React
  // успевает нарисовать раздел, не находит его и оставляет страницу наверху.
  // Отступ под липкую шапку задан разделу в CSS (scroll-margin-top).
  useEffect(() => {
    if (!location.hash) return;
    const target = document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (!target) return;
    const reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const frame = requestAnimationFrame(() => {
      target.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
    });
    return () => cancelAnimationFrame(frame);
  }, [location.pathname, location.hash, location.key]);

  // Страницу прокрутили — шапка плотнеет (header.css, .is-scrolled). Метка
  // стоит в самом верху документа: пока она видна, страница наверху.
  const { t } = useI18n();
  const sentinelRef = useRef(null);
  const [scrolled, setScrolled] = useState(false);
  useEffect(() => {
    const mark = sentinelRef.current;
    if (!mark || !('IntersectionObserver' in window)) return undefined;
    const observer = new IntersectionObserver(([entry]) => setScrolled(!entry.isIntersecting));
    observer.observe(mark);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    // Перевод разметки после перехода. Обёрнуто в try: setLanguage уходит в
    // legacy.js, а тот большой и ходит по DOM формы запуска. Ошибка внутри
    // прилетала бы сюда, в эффект React, и роняла всё приложение — вместо
    // непереведённой надписи человек получал чёрный экран.
    if (typeof window !== 'undefined' && window.setLanguage) {
      const savedLang = localStorage.getItem('ui_lang') || 'ru';
      try {
        window.setLanguage(savedLang);
      } catch (error) {
        console.error('Перевод страницы не применился', error);
      }
    }
  }, [location.pathname]);

  function closeAuth() {
    setOpenedMode(null);
    if (routeMode) navigate('/', { replace: true });
  }

  function changeAuthMode(next) {
    if (routeMode) navigate(MODE_ROUTE[next], { replace: true });
    else setOpenedMode(next);
  }

  return (
    <>
      <div className="grain" aria-hidden="true"></div>
      <a className="skip" href="#run" data-i18n="skip_link">Перейти к запуску</a>

      <span className="topbar__sentinel" ref={sentinelRef} aria-hidden="true" />
      <header className={'topbar' + (scrolled ? ' is-scrolled' : '')}>
        <div className="shell topbar__in">
          {/* Знак — домой. Столбики при наведении вздрагивают (header.css). */}
          <Link to="/" className="brand" aria-label={t('brand_aria', 'Peakclip, главная')}>
            <svg className="brand__mark" width="26" height="26" viewBox="0 0 26 26" aria-hidden="true">
              <rect className="brand__bar" style={{ '--i': 0 }} x="0" y="14" width="5" height="12" fill="#3da9fc" />
              <rect className="brand__bar" style={{ '--i': 1 }} x="7" y="8" width="5" height="18" fill="#d8ff3e" />
              <rect className="brand__bar" style={{ '--i': 2 }} x="14" y="0" width="5" height="26" fill="#ff4d2e" />
              <rect className="brand__bar" style={{ '--i': 3 }} x="21" y="11" width="5" height="15" fill="#ff5fc4" />
            </svg>
            <span className="brand__name">Peakclip</span>
          </Link>

          <TopNav section={section} lab={lab} authEnabled={authEnabled} />

          {/* Полоса действий: настройки интерфейса, аккаунт, главное действие.
              Одной высоты и одного облика — один ряд инструментов, а не
              четыре кнопки в четырёх стилях. */}
          <div className="rail">
            <HeaderSettings />
            <AccountChip onOpenAuth={setOpenedMode} />
            {/* На телефоне подпись прячется и остаётся стрелка, поэтому имя
                ссылки задано явно: без него читалка услышала бы пустую ссылку. */}
            <Link className="rail__cell rail__cta" to="/#run" aria-label={t('nav_btn', 'Вставить ссылку')}>
              <span className="rail__cta-text">{t('nav_btn', 'Вставить ссылку')}</span>
              <span className="rail__arrow" aria-hidden="true">
                <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
                  <path d="M2.5 9.5l7-7M4 2.5h5.5V8" stroke="currentColor" strokeWidth="1.8"
                        strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </span>
            </Link>
          </div>
        </div>
      </header>

      {/* Под шапкой, а не в ней: у плашки есть кнопка и текст с адресом, и в
          строке шапки на телефоне им места нет. */}
      <VerifyEmailNotice />
      <ActiveJobNotice />

      <main id="page-top">
        <Outlet />
      </main>

      <Footer />

      {gateReason && !authMode ? (
        <SignInPrompt
          reason={gateReason}
          onClose={() => setGateReason(null)}
          onChoose={(mode) => { setGateReason(null); setOpenedMode(mode); }}
        />
      ) : null}

      {authMode ? (
        <AuthModal mode={authMode} onModeChange={changeAuthMode} onClose={closeAuth} />
      ) : null}
    </>
  );
}
