/* Оценка клипа в бете: 0–3 и что не так.

   Шкала — как в лаборатории (clipGrades.js), с одним отличием: 0 здесь не
   «мимо», а сломанный клип — нет звука, плохая картинка. В обучение он не
   идёт, а 1–3 ложатся в датасет той же цифрой (app/jobs/beta_export.py).

   Ставится в двух местах — в окне клипа и в строке клипа в истории через
   общий React-компонент ClipVote, — и ложится в одну таблицу
   (PUT /api/runs/{прогон}/clips/{ключ}/rating, app/jobs/clip_feedback.py).
   Значит, и подписи, и запросы обязаны быть одни: две копии разошлись бы, и
   «2» в окне перестало бы значить то же, что в истории.

   Коды — те же, что проверяет сервер (app/api/schemas.py: ClipRatingRequest)
   и база (models/clip_feedback.py). Третий элемент — ключ словаря. Ступень —
   число, и 0 у неё настоящее: «нет оценки» — это null, а не 0. */
export const GRADES = [
  [0, 'Сломан', 'js_clip_rate_0'],
  [1, 'Слабый', 'js_clip_rate_1'],
  [2, 'Хороший', 'js_clip_rate_2'],
  [3, 'Очень сильный', 'js_clip_rate_3'],
];

/* Что не так — у двух нижних ступеней, и у каждой своё: у сломанного клипа
   спрашивают, что сломано, у слабого — что с ним не так. У хорошего и
   сильного «что не так» — странный вопрос; заметка есть у всех. */
export const BROKEN_REASONS = [
  ['no_audio', 'Нет звука', 'js_clip_rate_r_no_audio'],
  ['bad_video', 'Плохая картинка', 'js_clip_rate_r_bad_video'],
  ['desync', 'Звук не совпадает с картинкой', 'js_clip_rate_r_desync'],
];
export const WEAK_REASONS = [
  ['wrong_moment', 'Не тот момент', 'js_clip_rate_r_wrong_moment'],
  ['cut_start', 'Обрезано начало', 'js_clip_rate_r_cut_start'],
  ['cut_end', 'Обрезан конец', 'js_clip_rate_r_cut_end'],
  ['bad_frame', 'Плохой кадр 9:16', 'js_clip_rate_r_bad_frame'],
  ['subtitles', 'Субтитры', 'js_clip_rate_r_subtitles'],
  ['title', 'Название', 'js_clip_rate_r_title'],
];

/* Причины ступени и подпись над ними — [ключ словаря, запасной текст]. */
export function reasonsFor(grade) {
  if (grade === 0) return { reasons: BROKEN_REASONS, why: TEXT.whyBroken };
  if (grade === 1) return { reasons: WEAK_REASONS, why: TEXT.why };
  return { reasons: [], why: null };
}

export const asksWhy = (grade) => reasonsFor(grade).reasons.length > 0;

/* Подпись кнопки: цифра впереди, как у шкалы лаборатории. */
export const gradeLabel = (grade, label) => `${grade} · ${label}`;

export const NOTE_MAX = 1000;

// Остальные подписи блока: [ключ словаря, запасной текст].
export const TEXT = {
  question: ['js_clip_rate_q', 'Насколько хорош клип?'],
  why: ['js_clip_rate_why', 'Что не так?'],
  whyBroken: ['js_clip_rate_why_broken', 'Что сломано?'],
  note: ['js_clip_rate_note', 'Заметка — по желанию'],
  saved: ['js_clip_rate_saved', 'Оценка сохранена'],
  cleared: ['js_clip_rate_cleared', 'Оценка снята'],
  failed: ['js_clip_rate_failed', 'Оценка не сохранилась. Попробуйте ещё раз.'],
  signin: ['js_clip_rate_signin', 'Сессия закончилась — войдите снова, чтобы оценить клип.'],
  gone: ['js_clip_rate_gone', 'Клипа уже нет — оценивать нечего.'],
  clearHint: ['js_clip_rate_clear_hint', 'Нажмите ещё раз, чтобы снять оценку'],
};

function ratingUrl(runId, key) {
  return `/api/runs/${encodeURIComponent(runId)}/clips/${encodeURIComponent(key)}/rating`;
}

/* Сохранить оценку (rating = {grade, reasons, note}) или снять (null).
   Причины уходят только своей ступени: перешли с 0 на 1 — «нет звука» не
   едет вместе с ними. Возвращает {ok, rating, problem}: problem — 'signin'
   (сессия кончилась), 'gone' (клипа или прогона нет), 'failed' (всё
   остальное, включая сеть). */
export async function sendRating(runId, key, rating) {
  let response;
  try {
    const own = new Set(reasonsFor(rating && rating.grade).reasons.map(([value]) => value));
    response = await fetch(ratingUrl(runId, key), rating ? {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        grade: rating.grade,
        reasons: (rating.reasons || []).filter((reason) => own.has(reason)),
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
   (POST /api/clips/{id}/download). null означает отказ или отсутствие id:
   при известном id вызывающий не должен переходить по старой inline-ссылке. */
export async function downloadUrl(fileId, filename) {
  if (!fileId) return null;
  try {
    const response = await fetch(`/api/clips/${encodeURIComponent(fileId)}/download`,
      { method: 'POST', ...(filename ? {
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ filename }),
      } : {}) });
    const data = response.ok ? await response.json() : null;
    return (data && data.url) || null;
  } catch {
    return null;
  }
}
