import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import {
  GRADES, NOTE_MAX, TEXT, asksWhy, gradeLabel, reasonsFor, sendRating,
} from '../../clipRating.js';

/* Оценка клипа в бете — в строке клипа истории.

   Та же шкала 0–3, те же запросы и та же разметка, что в окне клипа
   (clipVote в legacy.js, общий .cvote в index.css): спрашивают об одном, и
   ответ ложится в одну таблицу. Запрос уходит сразу на нажатие, без
   «Отменить»: повторное нажатие на выбранную цифру снимает оценку.

   `saved` — то, что подтвердил сервер; на отказе строка возвращается к нему.
   Запросы одного клипа идут по очереди: каждый несёт оценку целиком, и
   заметка, ушедшая, пока сохранялось новое слово, вернула бы прежнее. */

const SAVED_FOR_MS = 4000;   // сколько висит «Оценка сохранена»

const same = (a, b) => JSON.stringify(a || null) === JSON.stringify(b || null);

/* `onSaved(rating)` — сервер принял оценку (null — снял): история запоминает
   её поверх своего ответа (historyView.applyMarks), иначе строка, собранная
   заново при раскрытии нарезки, показала бы прежнюю. */
export default function ClipVote({ runId, clipKey, rating = null, t, onSaved }) {
  const [saved, setSaved] = useState(rating);
  const [shown, setShown] = useState(rating);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState(null);   // {text, error}
  const latest = useRef(rating);     // последнее подтверждённое — для очереди
  const queue = useRef(Promise.resolve());
  const noteRef = useRef(null);
  const statusTimer = useRef(0);
  const qid = useId();

  /* История перечитана, и оценка там другая — её поставили в окне клипа.
     Сервер правдивее: берём его, если сами ничего не отправляем. Сравнение
     по содержимому — каждый ответ истории приходит новыми объектами. */
  const [server, setServer] = useState(rating);
  if (!same(server, rating)) {
    setServer(rating);
    if (!busy && !same(rating, saved)) {
      setSaved(rating);
      setShown(rating);
    }
  }

  /* Заметка — неуправляемое поле: значение держит сам input. Иначе каждый
     ответ на нажатие кнопки сбивал бы набираемый текст. Подтверждённую
     заметку ставим, только пока человек в поле не пишет. */
  useLayoutEffect(() => {
    latest.current = saved;
    const note = noteRef.current;
    if (note && document.activeElement !== note) note.value = (saved && saved.note) || '';
  }, [saved]);
  useEffect(() => () => clearTimeout(statusTimer.current), []);

  // Ступень — число, и 0 у неё настоящее: «нет оценки» — это null.
  const grade = shown && Number.isInteger(shown.grade) ? shown.grade : null;
  const reasons = new Set((shown && shown.reasons) || []);
  const own = reasonsFor(grade);
  const typed = () => (noteRef.current ? noteRef.current.value.trim() : '');

  function act(build) {
    queue.current = queue.current.then(async () => {
      const prev = latest.current;
      const next = build(prev);
      if (next === undefined) return;
      clearTimeout(statusTimer.current);
      setShown(next);
      setBusy(true);
      setStatus(null);
      const result = await sendRating(runId, clipKey, next);
      const truth = result.ok ? result.rating : prev;
      latest.current = truth;
      setSaved(truth);
      setShown(truth);
      setBusy(false);
      if (result.ok) {
        if (onSaved) onSaved(truth);
        setStatus({ text: t(...(next ? TEXT.saved : TEXT.cleared)) });
        statusTimer.current = setTimeout(() => setStatus(null), SAVED_FOR_MS);
      } else {
        setStatus({ text: t(...(TEXT[result.problem] || TEXT.failed)), error: true });
      }
    }).catch(() => {});
  }

  function pick(value) {
    act((prev) => {
      if (prev && prev.grade === value) return null;   // снять
      // Причины у ступеней свои: при переходе остаются только подходящие
      // новой (у 2 и 3 причин нет вовсе) — sendRating отсеивает остальные.
      const kept = asksWhy(value) && prev ? prev.reasons || [] : [];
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
  // Кнопки на время запроса не выключаются: порядок держит очередь, а
  // выключенная кнопка съела бы клик по слову сразу после заметки — уход из
  // поля отправляет её раньше, чем доходит клик.
  return (
    <section className="cvote cvote--line" aria-labelledby={qid} aria-busy={busy || undefined}>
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
      <p className={'cvote__status' + (status && status.error ? ' is-error' : '')}
         aria-live="polite">{status ? status.text : ''}</p>
    </section>
  );
}
