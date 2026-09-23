import { useEffect } from 'react';
import { useI18n } from '../../useI18n';
import { applyDevMode, readDevMode, useDevMode } from '../../useDevMode';
import LangFlag from './LangFlag';
import { LANGS } from './langs';
import { usePopover } from './usePopover';

/* «Язык и режим» — одна ячейка полосы шапки вместо двух.

   Раньше в шапке стояли рядом выбор языка (флаг, код, стрелка в рамке) и
   переключатель DEV (пунктирная рамка). Оба — настройки, которые трогают
   редко, а место занимали, как главные действия, и каждый в своём облике.
   Теперь это одна кнопка с флагом текущего языка, а меню под ней — языки и
   режим разработчика. Режим по-прежнему видно боковым зрением: пока он
   включён, на кнопке горит лазурный огонёк.

   Язык меняет window.setLanguage из public/i18n.js — он же переводит
   разметку с data-i18n и шлёт peakclip:lang, по которому обновляются
   React-экраны (useI18n) и эта кнопка. */

export default function HeaderSettings() {
  const { t, lang } = useI18n();
  const dev = useDevMode();
  const { open, close, boxRef, buttonProps, menuProps } = usePopover();

  // Режим, сохранённый в прошлый раз, включается при загрузке любой
  // страницы: служебные элементы прячет и показывает класс на body.
  useEffect(() => { applyDevMode(readDevMode()); }, []);

  const current = LANGS.find((item) => item.code === lang) || LANGS.find((item) => item.code === 'ru');

  function pick(code) {
    if (window.setLanguage) window.setLanguage(code);
    close(true);
  }

  return (
    <div className="hset" ref={boxRef}>
      <button
        type="button"
        className={'rail__cell hset__btn' + (open ? ' is-on' : '')}
        aria-label={`${t('hdr_settings', 'Язык и режим')}: ${current.name}${dev ? `, ${t('hdr_dev', 'режим разработчика')}` : ''}`}
        {...buttonProps}
      >
        <LangFlag code={current.code} />
        <span className="hset__code" aria-hidden="true">{current.code.toUpperCase()}</span>
        {dev && <span className="hset__led" aria-hidden="true" />}
        <svg className="rail__chev" width="10" height="6" viewBox="0 0 11 7" fill="none" aria-hidden="true">
          <path d="M1 1.2C2.6 2.9 4.2 4.6 5.5 5.8 6.9 4.5 8.5 2.8 10 1.4"
                stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
      </button>

      {open && (
        <div className="pop hset__menu" aria-label={t('hdr_settings', 'Язык и режим')} {...menuProps}>
          <p className="pop__label" aria-hidden="true">{t('hdr_lang', 'Язык интерфейса')}</p>
          <div className="hset__langs" role="group" aria-label={t('hdr_lang', 'Язык интерфейса')}>
            {LANGS.map((item, index) => (
              <button
                key={item.code}
                type="button"
                role="menuitemradio"
                aria-checked={item.code === current.code}
                className="pop__item hset__lang"
                style={{ '--i': index }}
                lang={item.code}
                onClick={() => pick(item.code)}
              >
                <LangFlag code={item.code} />
                <span>{item.name}</span>
              </button>
            ))}
          </div>

          <div className="pop__sep" role="separator" />

          {/* Переключатель, а не пункт меню: щелчок не закрывает меню —
              видно, что режим включился, и можно тут же выключить. */}
          <button
            type="button"
            role="menuitemcheckbox"
            aria-checked={dev}
            className="pop__item hset__dev"
            onClick={() => applyDevMode(!dev)}
          >
            <span className="hset__devtext">
              <b>{t('hdr_dev_title', 'Режим разработчика')}</b>
              <small>{t('set_dev_hint', 'Открывает служебные настройки метода отбора в форме запуска')}</small>
            </span>
            <span className="switch" aria-hidden="true"><i /></span>
          </button>
        </div>
      )}
    </div>
  );
}
