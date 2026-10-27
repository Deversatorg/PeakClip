import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';
import {
  GRADES, NOTE_MAX, TEXT, asksWhy, gradeLabel, reasonsFor,
} from '../../clipRating.js';
import { ClipVoteController } from '../../features/clip-editor/ClipVoteController';

/* Оценка клипа в истории и окне редактора использует одну шкалу и разметку.
   Запрос уходит сразу на нажатие, без
   «Отменить»: повторное нажатие на выбранную цифру снимает оценку.

   Один контроллер хранит подтверждённую оценку и очередь запросов. Два
   представления одного момента в топах получают один экземпляр; строка
   истории создаёт свой на время жизни компонента. */
export default function ClipVote(props) {
  return <ClipVoteView key={`${props.runId}:${props.clipKey}`} {...props} />;
}

function ClipVoteView({ runId, clipKey, rating = null, t, onSaved, controller, variant = 'line' }) {
  const [localController] = useState(() => new ClipVoteController(rating));
  const votes = controller || localController;
  useEffect(() => { localController.setOnSaved(onSaved); }, [localController, onSaved]);
  useEffect(() => () => localController.dispose(), [localController]);
  useEffect(() => { votes.reconcile(rating); }, [votes, rating]);
  const subscribe = useCallback(listener => votes.subscribe(listener), [votes]);
  const { saved, shown, busy, status } = useSyncExternalStore(
    subscribe, votes.getSnapshot, votes.getSnapshot);
  const noteRef = useRef(null);
  const qid = useId();

  /* Заметка — неуправляемое поле: значение держит сам input. Иначе каждый
     ответ на нажатие кнопки сбивал бы набираемый текст. Подтверждённую
     заметку ставим, только пока человек в поле не пишет. */
  useLayoutEffect(() => {
    const note = noteRef.current;
    if (note && document.activeElement !== note) note.value = (saved && saved.note) || '';
  }, [saved]);

  // Ступень — число, и 0 у неё настоящее: «нет оценки» — это null.
  const grade = shown && Number.isInteger(shown.grade) ? shown.grade : null;
  const reasons = new Set((shown && shown.reasons) || []);
  const own = reasonsFor(grade);
  const typed = () => (noteRef.current ? noteRef.current.value.trim() : '');

  function act(build) {
    void votes.act(runId, clipKey, build);
  }

  function pick(value) {
    act((prev) => {
      if (prev && prev.grade === value) return null;   // снять
      // Причины у ступеней свои: при переходе остаются только подходящие
      // новой (у 2 и 3 причин нет вовсе).
      const allowed = new Set(reasonsFor(value).reasons.map(([reason]) => reason));
      const kept = (prev?.reasons || []).filter(reason => allowed.has(reason));
      return { grade: value, reasons: kept, note: typed() };
    });
  }

  function toggle(reason) {
    act((prev) => {
      if (!prev) return undefined;
      const had = prev.reasons || [];
      const next = had.includes(reason) ? had.filter((one) => one !== reason) : [...had, reason];
      return { grade: prev.grade, reasons: next, note: typed() };
    });
  }

  function commitNote() {
    act((prev) => (prev && typed() !== (prev.note || '')
      ? { ...prev, note: typed() } : undefined));
  }

  const why = own.why ? t(...own.why) : '';
  const notePh = t(...TEXT.note);
  const statusText = status && (status.kind === 'error'
    ? t(...(TEXT[status.problem] || TEXT.failed))
    : t(...TEXT[status.kind]));
  // Кнопки на время запроса не выключаются: порядок держит очередь, а
  // выключенная кнопка съела бы клик по слову сразу после заметки — уход из
  // поля отправляет её раньше, чем доходит клик.
  return (
    <section className={'cvote' + (variant === 'line' ? ' cvote--line' : '')}
             aria-labelledby={qid} aria-busy={busy || undefined}>
      <div className="cvote__row">
        <span className="cvote__q" id={qid}>{t(...TEXT.question)}</span>
        <div className="cvote__acts" role="group" aria-labelledby={qid}>
          {GRADES.map(([value, label, key]) => (
            <button key={value} type="button" className="cvote__btn" data-grade={value}
                    aria-pressed={grade === value}
                    title={grade === value ? t(...TEXT.clearHint) : undefined}
                    onClick={() => pick(value)}>
              {gradeLabel(value, t(key, label))}
            </button>
          ))}
        </div>
      </div>
      <div className="cvote__more" hidden={grade === null}>
        <div className="cvote__why" role="group" aria-label={why} hidden={!asksWhy(grade)}>
          <span className="cvote__why-label" aria-hidden="true">{why}</span>
          {own.reasons.map(([value, label, key]) => (
            <button key={value} type="button" className="cvote__tag" data-reason={value}
                    aria-pressed={reasons.has(value)}
                    onClick={() => toggle(value)}>
              {t(key, label)}
            </button>
          ))}
        </div>
        <input ref={noteRef} type="text" className="cvote__note" maxLength={NOTE_MAX}
               autoComplete="off" placeholder={notePh} aria-label={notePh}
               onBlur={commitNote}
               onKeyDown={(event) => { if (event.key === 'Enter') commitNote(); }} />
      </div>
      <p className={'cvote__status' + (status?.kind === 'error' ? ' is-error' : '')}
         aria-live="polite">{statusText || ''}</p>
    </section>
  );
}
