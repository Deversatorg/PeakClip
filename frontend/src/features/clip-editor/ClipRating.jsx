import { useSyncExternalStore } from 'react';
import { NO_RATING } from '../clips/clipRatings';

/* Оценка момента 0–3 в карточке (служебная, .dev-only). Переключатель, а не
   кнопки: радиогруппа сама несёт «что выбрано», и читалка это слышит. Что
   выбрано и сохранено — features/clips/clipRatings, общее для карточек одного
   момента в двух топах. */
export default function ClipRating({ domKey, rating }) {
  const { ratings, candidate, version, texts } = rating;
  const state = useSyncExternalStore(
    ratings ? ratings.subscribe : noSubscribe,
    () => ratings ? ratings.get(candidate, version) : NO_RATING,
  );
  const busy = state.phase === 'saving';
  const label = value => rating.grades.find(g => g.value === value)?.label ?? value;
  const status = state.phase === 'saving' ? texts.saving
    : state.phase === 'saved' ? `${texts.saved}: ${label(state.saved)}`
      : state.phase === 'failed' ? `${texts.failed}: ${texts.retry}`
        : state.phase === 'norun' ? texts.noRun : '';
  return <div className="clip__rating dev-only" data-candidate={candidate} data-version={version}>
    <p className="clip__rating-label">{rating.question}</p>
    <div className="clip__rating-actions" role="radiogroup" aria-label={rating.question}>
      {rating.grades.map(({ value, label: text }) => <label className="clip__grade" key={value}>
        <input className="vh" type="radio" name={`grade-${domKey}`} value={value}
          checked={state.chosen === value} disabled={busy}
          onChange={() => { if (ratings) ratings.rate(candidate, version, value); }} />
        <span>{text}</span>
      </label>)}
    </div>
    <p className="clip__rating-hint">{rating.hint}{rating.optional ? ` ${rating.optional}` : null}</p>
    <div className="clip__rating-status" aria-live="polite"
      title={state.phase === 'failed' ? state.reason : undefined}>{status}</div>
  </div>;
}

const noSubscribe = () => () => {};
