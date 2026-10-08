import { useCallback, useEffect, useLayoutEffect, useRef } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { useI18n } from '../../useI18n';
import { useAccount } from '../../useAccount';
import { useRunActive } from '../../useRunActive';

/* Навигация шапки: две группы ссылок и одна бегущая черта под ними.

   Группы разные по смыслу, и это видно: слева — разделы главной страницы
   («Как работает», «Видео на выходе»: рассказ о продукте), за тонкой чертой —
   сам продукт («История», а в режиме разработчика ещё лаборатория). Раньше
   все стояли одним рядом и читались как равные.

   Черта под ссылками одна на всю навигацию и переезжает к той, на которую
   навели или перешли с клавиатуры, а уходя — возвращается к текущему
   разделу. Так видно и «где я», и «куда сейчас ведёт курсор», а движение
   одно и то же, а не мигание подчёркиваний. Черта двигается только
   transform: переносом и растяжением по ширине ссылки. */

export default function TopNav({ section, lab, authEnabled }) {
  const { t, lang } = useI18n();
  const location = useLocation();
  const { account } = useAccount();
  // Точка у «Истории», пока идёт нарезка: прогон живёт на сервере, и с любой
  // страницы видно, что работа идёт и где на неё смотреть (план 2026-10-07).
  const run = useRunActive(!!authEnabled && !!account);
  const navRef = useRef(null);
  const inkRef = useRef(null);

  // Текущий раздел — ссылка с aria-current, если она видна (узкая шапка и
  // выключенный режим разработчика прячут часть ссылок).
  const current = useCallback(() => {
    const nav = navRef.current;
    if (!nav) return null;
    return [...nav.querySelectorAll('a[aria-current]')].find((a) => a.offsetParent !== null) || null;
  }, []);

  const place = useCallback((target) => {
    const ink = inkRef.current;
    if (!ink) return;
    if (!target) { ink.classList.remove('is-on'); return; }
    // Первое появление — без переезда из левого края: черта возникает на
    // месте, а скользит уже между ссылками.
    if (!ink.classList.contains('is-on')) ink.classList.add('is-still');
    ink.style.transform = `translateX(${target.offsetLeft}px) scaleX(${target.offsetWidth})`;
    ink.classList.add('is-on');
    requestAnimationFrame(() => ink.classList.remove('is-still'));
  }, []);

  const settle = useCallback(() => place(current()), [place, current]);

  useLayoutEffect(settle, [settle, section, location.pathname, lab, authEnabled, lang]);

  useEffect(() => {
    window.addEventListener('resize', settle);
    window.addEventListener('peakclip:devmode', settle);
    // Шрифты догружаются после первой отрисовки и меняют ширину ссылок.
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(settle);
    return () => {
      window.removeEventListener('resize', settle);
      window.removeEventListener('peakclip:devmode', settle);
    };
  }, [settle]);

  const follow = (event) => {
    const link = event.target.closest('a');
    if (link && navRef.current.contains(link)) place(link);
  };

  return (
    <nav
      className="topnav"
      ref={navRef}
      aria-label={t('aria_nav', 'Разделы страницы')}
      onMouseOver={follow}
      onFocus={follow}
      onMouseLeave={settle}
      onBlur={settle}
    >
      {/* Разделы главной. Раздел, который сейчас перед глазами, отмечен
          aria-current="location" — и чертой, и для читалки. «Запустить»
          сюда не входит: на форму запуска ведёт главная кнопка справа. */}
      <Link className="topnav__link topnav__anchor" to="/#how"
            aria-current={section === 'how' ? 'location' : undefined}>
        {t('nav_how', 'Как работает')}
      </Link>
      <Link className="topnav__link topnav__anchor" to="/#shorts"
            aria-current={section === 'shorts' ? 'location' : undefined}>
        {t('nav_out', 'Видео на выходе')}
      </Link>

      {(lab || authEnabled) && <span className="topnav__sep topnav__anchor" aria-hidden="true" />}

      {/* Обучение и сравнение — инструменты разработки. Ссылка рисуется,
          только когда лаборатория есть на сервере, а видна — только в режиме
          разработчика (.dev-only прячет body без is-dev). */}
      {lab && <NavLink className="topnav__link dev-only" to="/training">{t('nav_training', 'Обучение')}</NavLink>}
      {lab && <NavLink className="topnav__link dev-only" to="/compare">{t('nav_compare', 'Сравнение')}</NavLink>}
      {/* История принадлежит аккаунту: у локального инструмента без
          аккаунтов её нет, и ссылка вела бы в объяснение, а не в раздел. */}
      {authEnabled && (
        <NavLink className={'topnav__link' + (run.active ? ' is-live' : '')} to="/history"
                 title={run.active ? t('nav_run_live', 'Идёт нарезка') : undefined}>
          {t('nav_history', 'История')}
          {run.active ? (
            <>
              <span className="topnav__live" aria-hidden="true" />
              <span className="vh">{', ' + t('nav_run_live', 'Идёт нарезка')}</span>
            </>
          ) : null}
        </NavLink>
      )}

      <span className="topnav__ink" ref={inkRef} aria-hidden="true" />
    </nav>
  );
}
