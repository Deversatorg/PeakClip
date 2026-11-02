/* Квота: заголовок режима разработчика и текст отказа тарифа.

   Остаток под кнопкой, цену записи и потолки тарифа в полях раньше вела
   здесь старая форма запуска; форма по умолчанию делает это сама
   (features/run/useQuota.ts), а старая удалена в этапе 5 (порция 5.3).

   Всё, что здесь решается, сервер решает ещё раз сам. */
import { quotaErrorText } from './quota.js';
import { readDevMode } from './useDevMode';

/* Заголовок «у меня включён DEV». Сам по себе он лимиты не снимает: сервер
   снимает их только тому, кому разрешено (администратору или всем на машине
   разработчика, см. app/jobs/quota.py unlimited). */
export function devHeaders() {
  return readDevMode() ? { 'X-Peakclip-Dev': '1' } : {};
}

function lang() {
  try { return localStorage.getItem('ui_lang') || 'ru'; } catch { return 'ru'; }
}

function t(key, fallback) {
  const dict = (window.translations && window.translations[lang()]) || {};
  return dict[key] || fallback;
}

/* Отказ тарифа (402 с кодом и числами) — словами интерфейса: редактор
   показывает его при отказе вшивания. */
export function quotaRefusal(detail) {
  return quotaErrorText(detail, t, lang());
}
