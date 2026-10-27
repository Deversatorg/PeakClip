import { useSyncExternalStore } from 'react'

/** Сообщения в контейнере #clipToasts. «Отменить» ловит legacy.js по классу
 *  и data-undo-key (handleClipManageClick). */
export default function ClipToasts({ store }) {
  const toasts = useSyncExternalStore(store.subscribe, store.getSnapshot)
  return toasts.map(toast => <div className={`cliptoast${toast.error ? ' cliptoast--error' : ''}`} key={toast.id}>
    <span className="cliptoast__text">{toast.text}</span>
    {toast.undoKey ? <>
      <button type="button" className="cliptoast__undo" data-undo-key={toast.undoKey}>{toast.undoLabel}</button>
      {/* Полоса убывает ровно за время ожидания: видно, сколько осталось передумать. */}
      <span className="cliptoast__timer" aria-hidden="true" style={{ animationDuration: `${toast.undoMs}ms` }} />
    </> : null}
  </div>)
}
