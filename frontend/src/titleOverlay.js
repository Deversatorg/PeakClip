/* Раскладка заголовка для живого превью.

   Повторяет format_title_for_overlay из app/src/subtitles.py — именно она
   решает, как заголовок ляжет в кадр при прожиге. Здесь она нужна потому, что
   превью обновляется на каждое нажатие клавиши, и спрашивать об этом сервер
   означало бы запрос на букву.

   Две реализации одного правила — плата за живое превью, и её сторожат тесты:
   app/tests/test_title_overlay.cjs и app/tests/test_title_style.py гоняют
   ОДИН И ТОТ ЖЕ список случаев через JS и через Python и требуют совпадения.
   Разойтись молча они не могут. */

const MAX_LINE_LEN = 22;

export function formatTitleForOverlay(titleText, maxLineLen = MAX_LINE_LEN) {
  if (!titleText) return '';
  const words = String(titleText).trim().toUpperCase().split(/\s+/).filter(Boolean);
  if (!words.length) return '';

  // Короткий заголовок остаётся одной строкой: ломать его пополам ради
  // симметрии значит делать из двух слов две строки.
  if (words.length <= 3 && String(titleText).length <= maxLineLen) {
    return words.join(' ');
  }

  // Иначе — две строки, шов ищется там, где половины ближе всего по длине.
  const totalLen = words.reduce((sum, w) => sum + w.length, 0) + words.length - 1;
  const midTarget = totalLen / 2;
  let bestIdx = 1;
  let bestDiff = Infinity;
  let curLen = 0;
  for (let i = 0; i < words.length - 1; i += 1) {
    curLen += words[i].length + (i > 0 ? 1 : 0);
    const diff = Math.abs(curLen - midTarget);
    if (diff < bestDiff) {
      bestDiff = diff;
      bestIdx = i + 1;
    }
  }
  return `${words.slice(0, bestIdx).join(' ')}\n${words.slice(bestIdx).join(' ')}`;
}
