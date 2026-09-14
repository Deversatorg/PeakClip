import { Outlet, Link, useLocation, useNavigate } from 'react-router-dom';
import { useEffect, useState } from 'react';
import Footer from './Footer';
import DevModeToggle from './DevModeToggle';
import AccountChip from './auth/AccountChip';
import AuthModal from './auth/AuthModal';
import { useLab } from '../useLab';

/* Окно входа живёт здесь, а не на странице: его открывают из шапки, и оно
   должно переживать переход между разделами. Прямые ссылки /login и /signup
   открывают то же окно поверх главной — так у входа есть адрес, но нет
   отдельной пустой страницы, которую пришлось бы содержать. */
const ROUTE_MODE = { '/login': 'login', '/signup': 'signup' };
const MODE_ROUTE = { login: '/login', signup: '/signup' };

export default function Layout() {
  const location = useLocation();
  const navigate = useNavigate();
  const routeMode = ROUTE_MODE[location.pathname] || null;
  const [openedMode, setOpenedMode] = useState(null);
  const authMode = openedMode || routeMode;
  const lab = useLab();

  useEffect(() => {
    // When route changes, refresh i18n texts if available
    if (typeof window !== 'undefined' && window.setLanguage) {
      const savedLang = localStorage.getItem('ui_lang') || 'ru';
      window.setLanguage(savedLang);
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

      <header className="topbar">
        <div className="shell topbar__in">
          <Link to="/" className="brand" aria-label="Peakclip, главная">
            <svg className="brand__mark" width="26" height="26" viewBox="0 0 26 26" aria-hidden="true">
              <rect x="0" y="14" width="5" height="12" fill="#3da9fc" />
              <rect x="7" y="8" width="5" height="18" fill="#d8ff3e" />
              <rect x="14" y="0" width="5" height="26" fill="#ff4d2e" />
              <rect x="21" y="11" width="5" height="15" fill="#ff5fc4" />
            </svg>
            <span className="brand__name">Peakclip</span>
          </Link>

          <nav className="topnav" aria-label="Разделы страницы" data-i18n-aria="aria_nav">
            {/* Обучение и сравнение — инструменты разработки: ссылка есть
                только тогда, когда лаборатория есть и на сервере. */}
            {lab && <Link to="/training">Обучение</Link>}
            {lab && <Link to="/compare">Сравнение</Link>}
            <Link to="/history">История</Link>
          </nav>

          <div className="langsel" id="langsel">
            <button
              type="button"
              className="langsel__btn"
              id="langBtn"
              aria-haspopup="listbox"
              aria-expanded="false"
              aria-label="Язык интерфейса"
            >
              <span className="langsel__flag" id="langFlag"></span>
              <span className="langsel__code" id="langCode">RU</span>
              <svg className="langsel__chev" width="11" height="7" viewBox="0 0 11 7" fill="none" aria-hidden="true">
                <path
                  d="M1 1.2C2.6 2.9 4.2 4.6 5.5 5.8 6.9 4.5 8.5 2.8 10 1.4"
                  stroke="currentColor"
                  strokeWidth="1.6"
                  strokeLinecap="round"
                />
              </svg>
            </button>
            <ul className="langsel__list sketchy" id="langList" role="listbox" aria-label="Язык интерфейса" hidden></ul>
          </div>

          <DevModeToggle />

          <AccountChip onOpenAuth={setOpenedMode} />

          <a className="btn btn--sm" href="/#run" data-i18n="nav_btn">Вставить ссылку</a>
        </div>
      </header>

      <main id="page-top">
        <Outlet />
      </main>

      <Footer />

      {authMode ? (
        <AuthModal mode={authMode} onModeChange={changeAuthMode} onClose={closeAuth} />
      ) : null}
    </>
  );
}
