import { useEffect, useRef, useState } from 'react';
import { AlertIcon } from './HistoryIcons';

/* Окно «Очистить всю историю?».

   Одно из двух действий в истории, которое спрашивает подтверждение: оно
   массовое и необратимое, и пяти секунд «Отменить» на таком масштабе мало.
   Поэтому окно говорит прямо и с числами — что удалится, сколько места
   освободится, что вернуть нельзя и чего очистка НЕ коснётся (идущий прогон,
   потраченные минуты): именно в этих местах человек обычно додумывает худшее.

   Фокус при открытии — на «Отмена»: Enter по привычке не должен стирать
   историю. Кнопка удаления залита сигнальным цветом и стоит второй.

   Механика — нативный <dialog>, как у окна клипа: ловушку фокуса, Esc и
   инертный фон браузер делает сам. Закрытие — с короткой анимацией: класс
   is-closing, и окно закрывается, когда она доиграла. */

function closeAnimated(dialog) {
  const reduce = typeof window !== 'undefined' && window.matchMedia
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduce) {
    dialog.close();
    return;
  }
  dialog.classList.add('is-closing');
  const finish = () => {
    dialog.removeEventListener('animationend', onEnd);
    dialog.classList.remove('is-closing');
    if (dialog.open) dialog.close();
  };
  const onEnd = (event) => { if (event.target === dialog) finish(); };
  dialog.addEventListener('animationend', onEnd);
  // Страховка: анимация может не начаться (вкладка в фоне) — окно всё равно закроется.
  setTimeout(finish, 320);
}

export default function ClearHistoryDialog({ open, facts, t, onCancel, onConfirm }) {
  const ref = useRef(null);
  const cancelRef = useRef(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.classList.remove('is-closing');
      dialog.showModal();
      if (cancelRef.current) cancelRef.current.focus();
    } else if (!open && dialog.open) {
      closeAnimated(dialog);
    }
  }, [open]);

  function cancel() {
    if (busy) return;
    // Откроют заново — без следа прошлой попытки.
    setError('');
    onCancel();
  }

  async function confirm() {
    setBusy(true);
    setError('');
    try {
      await onConfirm();
    } catch (exc) {
      setError(exc && exc.code === 'signin'
        ? t('prof_err_signin', 'Сессия закончилась — войдите снова, чтобы продолжить.')
        : t('prof_clear_err', 'Не получилось очистить историю. Проверьте соединение и попробуйте ещё раз.'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={ref}
      className="histdialog"
      aria-labelledby="histdlg-title"
      aria-describedby="histdlg-desc"
      // Esc: закрыть так же, как «Отмена», — с анимацией и не посреди удаления.
      onCancel={(event) => { event.preventDefault(); cancel(); }}
      // Щелчок по затемнению вокруг окна — тоже «Отмена».
      onClick={(event) => { if (event.target === ref.current) cancel(); }}
    >
      <div className="histdialog__panel">
        <span className="histdialog__icon"><AlertIcon /></span>
        <h2 id="histdlg-title" className="histdialog__title">
          {t('prof_clear_title', 'Очистить всю историю?')}
        </h2>
        <div id="histdlg-desc" className="histdialog__body">
          <p>{facts.lede}</p>
          {facts.list.length ? (
            <ul className="histdialog__facts">
              {facts.list.map((line) => <li key={line}>{line}</li>)}
            </ul>
          ) : null}
          <p className="histdialog__warn">
            {t('prof_clear_warn', 'Вернуть удалённое будет нельзя.')}
          </p>
          <p className="histdialog__note">
            {t('prof_clear_note',
              'Не затронется прогон, который идёт сейчас. Потраченные минуты тарифа не возвращаются.')}
          </p>
        </div>
        {error ? <p className="histdialog__error" role="alert">{error}</p> : null}
        <div className="histdialog__acts">
          <button ref={cancelRef} type="button" className="btn btn--sm btn--ghost histdialog__cancel"
                  onClick={cancel} disabled={busy}>
            {t('prof_clear_cancel', 'Отмена')}
          </button>
          <button type="button" className="btn btn--sm histdialog__confirm"
                  onClick={confirm} disabled={busy} aria-busy={busy}>
            {busy ? t('prof_clear_busy', 'Удаляю…') : facts.confirm}
          </button>
        </div>
      </div>
    </dialog>
  );
}
