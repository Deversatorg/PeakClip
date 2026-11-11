/* Сообщение об удалении: React-контейнер следует за открытым окном, а
   обработчик «Отменить» берётся из страницы при каждом показе. */
import { clipToastBox, showToastIn } from './toastHost.jsx'

export function showClipToastPage(text, { undoKey = '', error = false }, ports) {
  return showToastIn(clipToastBox(ports.dialog()), text, {
    error, undoKey,
    undoLabel: undoKey ? ports.undoLabel() : '',
    undoMs: ports.undoMs,
  }, ports.undo)
}
