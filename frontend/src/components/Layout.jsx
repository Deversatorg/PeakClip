import { Outlet, Link, useLocation } from 'react-router-dom';
import { useEffect } from 'react';
import Footer from './Footer';

export default function Layout() {
  const location = useLocation();

  useEffect(() => {
    // When route changes, refresh i18n texts if available
    if (typeof window !== 'undefined' && window.setLanguage) {
      const savedLang = localStorage.getItem('ui_lang') || 'ru';
      window.setLanguage(savedLang);
    }
  }, [location.pathname]);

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
            <a href="/#how" data-i18n="nav_how">Как работает</a>
            <a href="/#shorts" data-i18n="nav_out">Видео на выходе</a>
            <a href="/#run" data-i18n="nav_run">Запустить</a>
            <Link to="/training">Обучение</Link>
            <Link to="/compare">Сравнение</Link>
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

          <a className="btn btn--sm" href="/#run" data-i18n="nav_btn">Вставить ссылку</a>
        </div>
      </header>

      <main id="page-top">
        <Outlet />
      </main>

      <Footer />
    </>
  );
}
