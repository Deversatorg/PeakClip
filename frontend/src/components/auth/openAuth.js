/* Открыть окно входа поверх текущей страницы, а не переходом на /login.

   Ссылка /login открывает окно поверх главной, и после входа человек
   оказывался на главной — хотя шёл в профиль или историю. Кнопки «Войти» на
   таких страницах зовут окно на месте (его держит Layout), а адрес /login
   остаётся в href: открыть в новой вкладке по-прежнему можно. */

export const OPEN_AUTH_EVENT = 'peakclip:open-auth';

export function openAuthInPlace(event, mode = 'login') {
  // Ctrl/Cmd/Shift-клик и средняя кнопка — это «открыть отдельно», их не трогаем.
  if (event.defaultPrevented || event.button !== 0
      || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  window.dispatchEvent(new CustomEvent(OPEN_AUTH_EVENT, { detail: { mode } }));
}
