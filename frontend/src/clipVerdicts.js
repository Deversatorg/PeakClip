/* Оценка клипа в бете: «беру / так себе / мимо» и что не так.

   Ставится в двух местах — в окне клипа (legacy.js) и в строке клипа в
   истории (pages/profile/ClipVote.jsx), — и ложится в одну таблицу
   (PUT /api/runs/{прогон}/clips/{ключ}/rating, app/jobs/clip_feedback.py).
   Значит, и слова, и запросы обязаны быть одни: две копии разошлись бы, и
   «так себе» в окне перестало бы значить то же, что в истории.

   Коды — те же, что проверяет сервер (app/api/schemas.py: ClipRatingRequest)
   и база (models/clip_feedback.py). Третий элемент — ключ словаря. */
export const VERDICTS = [
  ['take', 'Беру', 'js_clip_rate_take'],
  ['meh', 'Так себе', 'js_clip_rate_meh'],
  ['miss', 'Мимо', 'js_clip_rate_miss'],
];

// Причины спрашиваются только у «так себе» и «мимо»: у взятого клипа
// «что не так» — странный вопрос, а заметка есть у всех трёх.
export const REASONS = [
  ['wrong_moment', 'Не тот момент', 'js_clip_rate_r_wrong_moment'],
  ['cut_start', 'Обрезано начало', 'js_clip_rate_r_cut_start'],
  ['cut_end', 'Обрезан конец', 'js_clip_rate_r_cut_end'],
  ['bad_frame', 'Плохой кадр 9:16', 'js_clip_rate_r_bad_frame'],
  ['subtitles', 'Субтитры', 'js_clip_rate_r_subtitles'],
  ['title', 'Название', 'js_clip_rate_r_title'],
];

export const NOTE_MAX = 1000;

// Остальные подписи блока: [ключ словаря, запасной текст].
export const TEXT = {
  question: ['js_clip_rate_q', 'Взяли бы этот клип?'],
  why: ['js_clip_rate_why', 'Что не так?'],
  note: ['js_clip_rate_note', 'Заметка — по желанию'],
  saved: ['js_clip_rate_saved', 'Оценка сохранена'],
  cleared: ['js_clip_rate_cleared', 'Оценка снята'],
  failed: ['js_clip_rate_failed', 'Оценка не сохранилась. Попробуйте ещё раз.'],
  signin: ['js_clip_rate_signin', 'Сессия закончилась — войдите снова, чтобы оценить клип.'],
  gone: ['js_clip_rate_gone', 'Клипа уже нет — оценивать нечего.'],
  clearHint: ['js_clip_rate_clear_hint', 'Нажмите ещё раз, чтобы снять оценку'],
};

export const asksWhy = (verdict) => verdict === 'meh' || verdict === 'miss';

function ratingUrl(runId, key) {
  return `/api/runs/${encodeURIComponent(runId)}/clips/${encodeURIComponent(key)}/rating`;
}

/* Сохранить оценку (rating = {verdict, reasons, note}) или снять (null).
   Возвращает {ok, rating, problem}: problem — 'signin' (сессия кончилась),
   'gone' (клипа или прогона нет), 'failed' (всё остальное, включая сеть). */
export async function sendRating(runId, key, rating) {
  let response;
  try {
    response = await fetch(ratingUrl(runId, key), rating ? {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        verdict: rating.verdict,
        reasons: asksWhy(rating.verdict) ? (rating.reasons || []) : [],
        note: String(rating.note || '').slice(0, NOTE_MAX),
      }),
    } : { method: 'DELETE' });
  } catch {
    return { ok: false, rating: null, problem: 'failed' };
  }
  if (response.status === 401) return { ok: false, rating: null, problem: 'signin' };
  if (response.status === 404) return { ok: false, rating: null, problem: 'gone' };
  if (!response.ok) return { ok: false, rating: null, problem: 'failed' };
  if (!rating) return { ok: true, rating: null, problem: '' };
  try {
    const data = await response.json();
    return { ok: true, rating: data.rating || null, problem: '' };
  } catch {
    return { ok: false, rating: null, problem: 'failed' };
  }
}

/* Свежая ссылка на скачивание файла клипа — и заодно сигнал беты «взял»
   (POST /api/clips/{id}/download). null — ссылки нет: вызывающий качает тем,
   что у него уже есть. */
export async function downloadUrl(fileId) {
  if (!fileId) return null;
  try {
    const response = await fetch(`/api/clips/${encodeURIComponent(fileId)}/download`,
      { method: 'POST' });
    const data = response.ok ? await response.json() : null;
    return (data && data.url) || null;
  } catch {
    return null;
  }
}
