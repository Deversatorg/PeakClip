import { useState } from 'react';

function errorMessage(payload, fallback) {
  if (typeof payload?.detail === 'string') return payload.detail;
  return fallback;
}

export default function PilotFeedback({ runId, initialFeedback, t }) {
  const [rating, setRating] = useState(initialFeedback?.rating ?? null);
  const [note, setNote] = useState(initialFeedback?.note ?? '');
  const [saved, setSaved] = useState(initialFeedback || null);
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState('');

  async function submit(event) {
    event.preventDefault();
    const cleanNote = note.trim();
    if (rating === null && !cleanNote) {
      setMessage(t('pilot_feedback_required', 'Поставьте оценку или напишите комментарий.'));
      return;
    }
    setPending(true);
    setMessage('');
    try {
      const response = await fetch(`/api/runs/${encodeURIComponent(runId)}/pilot-feedback`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ rating, note: cleanNote }),
      });
      const data = await response.json().catch(() => null);
      if (!response.ok) {
        throw new Error(errorMessage(data,
          t('pilot_feedback_failed', 'Не удалось сохранить отзыв. Попробуйте ещё раз.')));
      }
      setSaved(data.feedback);
      setNote(data.feedback.note);
      setMessage(t('pilot_feedback_saved', 'Спасибо, отзыв сохранён. Его можно изменить.'));
    } catch (error) {
      setMessage(error.message || t('pilot_feedback_failed', 'Не удалось сохранить отзыв. Попробуйте ещё раз.'));
    } finally {
      setPending(false);
    }
  }

  return (
    <details className="pilot-feedback">
      <summary>
        {saved
          ? t('pilot_feedback_edit', 'Ваш отзыв · изменить')
          : t('pilot_feedback_open', 'Оценить результат нарезки')}
      </summary>
      <form onSubmit={submit} className="pilot-feedback__form">
        <p className="pilot-feedback__intro">
          {t('pilot_feedback_intro',
            'Оцените выбор момента, субтитры, кадрирование и время ожидания. Можно оставить только оценку или комментарий.')}
        </p>
        <fieldset className="pilot-feedback__scores" disabled={pending}>
          <legend>{t('pilot_feedback_score', 'Оценка результата')}</legend>
          <div className="pilot-feedback__score-list">
            {[1, 2, 3, 4, 5].map((value) => (
              <button key={value} type="button" className="pilot-feedback__score"
                      aria-pressed={rating === value}
                      aria-label={`${value} ${t('pilot_feedback_of_five', 'из 5')}`}
                      onClick={() => {
                        setRating(rating === value ? null : value);
                        setMessage('');
                      }}>
                {value}
              </button>
            ))}
          </div>
        </fieldset>
        <label className="pilot-feedback__note">
          <span>{t('pilot_feedback_note', 'Комментарий')}</span>
          <textarea value={note} onChange={(event) => {
                      setNote(event.target.value);
                      setMessage('');
                    }}
                    disabled={pending} maxLength={2000} rows={3}
                    placeholder={t('pilot_feedback_placeholder',
                      'Например: момент выбран хорошо, но субтитры закрывают лицо')}/>
        </label>
        <div className="pilot-feedback__bottom">
          <span className="pilot-feedback__length">{note.length}/2000</span>
          <button type="submit" className="btn btn--sm" disabled={pending}>
            {pending ? t('pilot_feedback_saving', 'Сохраняем…')
              : t('pilot_feedback_submit', 'Отправить отзыв')}
          </button>
        </div>
        <p className="pilot-feedback__message" role="status" aria-live="polite">{message}</p>
      </form>
    </details>
  );
}
