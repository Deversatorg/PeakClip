/* Значки действий истории. Штрих — как у «Скачать» и «Редактировать» в той же
   строке (24×24, круглые концы), чтобы новые кнопки не выглядели пришлыми.
   Состояние «включено» — заливкой, а не другим значком: залитая звезда и
   залитая булавка читаются как «отмечено» без подписи. Все значки
   декоративные: смысл несёт подпись кнопки (aria-label). */

const STROKE = {
  fill: 'none', stroke: 'currentColor', strokeWidth: 2,
  strokeLinecap: 'round', strokeLinejoin: 'round',
};

export function StarIcon({ size = 18, filled = false, className = '' }) {
  return (
    <svg className={'hicon hicon--star ' + className} width={size} height={size}
         viewBox="0 0 24 24" aria-hidden="true">
      <path {...STROKE} fill={filled ? 'currentColor' : 'none'}
            d="M12 2.8l2.8 5.7 6.3.9-4.6 4.4 1.1 6.2L12 17l-5.6 3 1.1-6.2L2.9 9.4l6.3-.9z" />
    </svg>
  );
}

/* Булавка. Открепленная стоит наклонно, закреплённая — прямо и «вдавлена»
   (поворот и сдвиг — в CSS по aria-pressed кнопки). */
export function PinIcon({ size = 18, filled = false, className = '' }) {
  return (
    <svg className={'hicon hicon--pin ' + className} width={size} height={size}
         viewBox="0 0 24 24" aria-hidden="true">
      <path {...STROKE} d="M12 17v5" />
      <path {...STROKE} fill={filled ? 'currentColor' : 'none'}
            d="M9 3h6l-1 6 3.5 3.5V15h-11v-2.5L10 9z" />
    </svg>
  );
}

export function TrashIcon({ size = 16, className = '' }) {
  return (
    <svg className={'hicon hicon--trash ' + className} width={size} height={size}
         viewBox="0 0 24 24" aria-hidden="true">
      <path {...STROKE} d="M3.5 6.5h17" />
      <path {...STROKE} d="M9 6.5V4.2c0-.7.5-1.2 1.2-1.2h3.6c.7 0 1.2.5 1.2 1.2v2.3" />
      <path {...STROKE} d="M18.5 6.5l-.9 13.1c-.1 1-.9 1.9-2 1.9H8.4c-1.1 0-1.9-.9-2-1.9L5.5 6.5" />
      <path {...STROKE} d="M10 11v6M14 11v6" />
    </svg>
  );
}

export function AlertIcon({ size = 22, className = '' }) {
  return (
    <svg className={'hicon ' + className} width={size} height={size} viewBox="0 0 24 24"
         aria-hidden="true">
      <path {...STROKE} d="M10.3 3.9L2.4 17.6c-.7 1.2.2 2.7 1.6 2.7h16c1.4 0 2.3-1.5 1.6-2.7L13.7 3.9c-.7-1.2-2.5-1.2-3.4 0z" />
      <path {...STROKE} d="M12 9.2v4.6" />
      <circle cx="12" cy="17" r="1.15" fill="currentColor" />
    </svg>
  );
}
