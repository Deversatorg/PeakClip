import { createPortal } from 'react-dom';
import { UNDO_MS } from './useHistoryActions';

/* Сообщения истории: «Нарезка удалена — Отменить» и отказы.

   Тот же вид, что у сообщений в окне прогона (.cliptoast в index.css):
   удаление ведёт себя одинаково в двух местах сайта, и выглядеть должно так
   же. Полоска внизу убывает ровно за UNDO_MS — видно, сколько осталось
   передумать. Фокус сообщение не забирает: о нём говорит aria-live. */
export default function HistoryToasts({ toasts, t }) {
  if (typeof document === 'undefined') return null;
  return createPortal(
    <div className="cliptoasts proftoasts" role="status" aria-live="polite">
      {toasts.map((toast) => (
        <div key={toast.id} className={'cliptoast' + (toast.error ? ' cliptoast--error' : '')}>
          <span className="cliptoast__text">{toast.text}</span>
          {toast.undo ? (
            <>
              <button type="button" className="cliptoast__undo" onClick={toast.undo}>
                {t('js_undo', 'Отменить')}
              </button>
              <span className="cliptoast__timer" aria-hidden="true"
                    style={{ animationDuration: `${UNDO_MS}ms` }} />
            </>
          ) : null}
        </div>
      ))}
    </div>,
    document.body,
  );
}
