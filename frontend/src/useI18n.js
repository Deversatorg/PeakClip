import { useCallback, useEffect, useState } from 'react';

/* Переводы для React-экранов.

   Существующий window.setLanguage (public/i18n.js) обходит DOM и правит узлы с
   data-i18n. Для страниц, которые уже есть, этого достаточно: их разметка
   лежит в документе к моменту вызова. Модалка и профиль монтируются позже — и
   окно, открытое после смены языка, осталось бы с текстами по умолчанию.

   Поэтому новые экраны читают тот же словарь window.translations напрямую и
   слушают событие peakclip:lang, которое setLanguage теперь шлёт (так же, как
   DevModeToggle шлёт peakclip:devmode). Второго словаря не появляется: ключи
   те же, файл тот же. */

const LANG_KEY = 'ui_lang';
export const LANG_EVENT = 'peakclip:lang';

export function readLang() {
  try {
    return localStorage.getItem(LANG_KEY) || 'ru';
  } catch {
    return 'ru'; // приватный режим браузера
  }
}

export function useI18n() {
  const [lang, setLang] = useState(readLang);

  useEffect(() => {
    const onLang = (event) => setLang(event?.detail?.lang || readLang());
    window.addEventListener(LANG_EVENT, onLang);
    return () => window.removeEventListener(LANG_EVENT, onLang);
  }, []);

  /* Цепочка запасных: выбранный язык, затем английский, затем текст из самого
     компонента. Ключи экранов аккаунта переведены на русский и английский; для
     остальных пяти языков словаря отдаёт английский, а не дырку в интерфейсе.
     Русский по умолчанию здесь не годится: польскому или немецкому читателю
     английская подпись понятнее русской. */
  const t = useCallback((key, fallback = '') => {
    const dictionaries = (typeof window !== 'undefined' && window.translations) || {};
    const value = dictionaries[lang]?.[key];
    if (value !== undefined) return value;
    const english = dictionaries.en?.[key];
    if (english !== undefined) return english;
    const russian = dictionaries.ru?.[key];
    return russian !== undefined ? russian : fallback;
  }, [lang]);

  return { t, lang };
}
