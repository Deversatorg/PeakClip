import { useSyncExternalStore } from 'react'

/** Сообщения в контейнере #clipToasts. «Отменить» отдаёт странице ключ
 *  отложенного удаления (onUndo, 6.3в). */
export default function ClipToasts({ store, onUndo = /** @type {((key: string) => void) | undefined} */ (undefined) }) {
  const toasts = useSyncExternalStore(store.subscribe, store.getSnapshot)
  return toasts.map(toast => <div className={`cliptoast${toast.error ? ' cliptoast--error' : ''}`} key={toast.id}>
    <span className="cliptoast__text">{toast.text}</span>
    {toast.undoKey ? <>
      <button type="button" className="cliptoast__undo" data-undo-key={toast.undoKey}
        onClick={() => onUndo?.(toast.undoKey)}>{toast.undoLabel}</button>
      {/* Полоса убывает ровно за время ожидания: видно, сколько осталось передумать. */}
      <span className="cliptoast__timer" aria-hidden="true" style={{ animationDuration: `${toast.undoMs}ms` }} />
    </> : null}
  </div>)
}
