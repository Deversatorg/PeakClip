/* Тексты отказов сервера на удаление клипа, дорезку и замену.

   Только чистые функции — без DOM и глобалов. Словарь страницы, текст отказа по
   тарифу и тексты форм подставляет управление набором (editorPageManage). Всё,
   что берётся у страницы, сюда
   приходит функцией: say — перевод со словарём, выбранным обёрткой, quota и
   serverText — тексты, которые строят форма тарифа и форма входа. Таблицы кодов
   и порядок проверок — здесь. */

/** Перевод по ключу словаря страницы; ключа в словаре нет — запасной текст. */
export type Say = (key: string, fallback: string) => string

/** Строка таблицы кодов: ключ словаря и запасной текст. */
type Reason = readonly [key: string, text: string]

/** Что сервер прислал в detail отказа: объект с кодом и лимитами. */
export interface RefusalDetail {
  code?: string
  allowed?: number
  [field: string]: unknown
}

/** Тексты, которые строит не этот модуль. */
export interface RefusalTexts {
  say: Say
  /** Отказ по тарифу (402): его текст строит форма тарифа. */
  quota(detail: RefusalDetail): string
  /** Текст по коду-строке, если его знает форма входа; пустой — не знает. */
  serverText(code: string): string
}

/** Причина отказа удалить клип — по коду сервера (jobs/clip_manage.ClipManageError). */
export function deleteRefusalText(code: string, say: Say): string {
  const known: Record<string, Reason> = {
    run_active: ['js_del_err_run_active', 'Дождитесь конца нарезки: пока она идёт, клипы удалять нельзя'],
    comparison: ['js_del_err_comparison', 'В слепом сравнении клипы не удаляются'],
    render_pending: ['js_del_err_render', 'Клип сейчас перерисовывается — удалите его, когда перерисовка закончится'],
    clip_busy: ['js_del_err_busy', 'Клип сейчас заменяется — удалите его, когда замена закончится'],
  }
  const [key, text] = known[code] || ['js_del_err', 'Клип не удалён. Попробуйте ещё раз.']
  return say(key, text)
}

/** Число лимита из отказа сервера; нет числа — null, и текст идёт без него. */
export function limitOf(value: unknown): string | null {
  if (typeof value === 'number') return Number.isFinite(value) ? String(value) : null
  if (typeof value === 'string' && value.trim() && Number.isFinite(Number(value))) return value.trim()
  return null
}

/** Отказ сервера — словами: коды jobs/extend.request_ops и лимиты тарифа. */
export function clipOpsRefusal(
  status: number,
  detail: RefusalDetail | string | null | undefined,
  texts: RefusalTexts,
): string {
  const d: RefusalDetail = detail && typeof detail === 'object' ? detail : {}
  // Без числа в отказе — тот же смысл без числа, а не «до undefined клипов».
  const allowed = limitOf(d.allowed)
  if (d.code === 'plan_clips') {
    return allowed === null
      ? texts.say('js_ops_err_plan_clips_any', 'По тарифу в этот прогон больше клипов не добавить.')
      : texts.say('js_ops_err_plan_clips', 'По тарифу в прогоне может быть до {n} клипов.').replace('{n}', allowed)
  }
  if (d.code === 'plan_clip_ops') {
    return allowed === null
      ? texts.say('js_ops_err_plan_ops_any', 'Замены и добавления по тарифу в этом прогоне закончились.')
      : texts.say('js_ops_err_plan_ops', 'По тарифу в прогоне до {n} замен и добавлений — они закончились.')
        .replace('{n}', allowed)
  }
  if (status === 402) return texts.quota(d)
  if (status === 429) return texts.say('js_ops_err_rate', 'Слишком часто — попробуйте через несколько минут.')
  if (typeof detail === 'string') {
    const text = texts.serverText(detail)
    if (text) return text
  }
  const known: Record<string, Reason> = {
    run_active: ['js_ops_err_run_active', 'Дождитесь конца нарезки — потом можно дорезать.'],
    busy: ['js_ops_err_busy', 'Сейчас идёт другая нарезка — дорежем, когда она закончится.'],
    comparison: ['js_ops_err_comparison', 'В слепом сравнении набор клипов не меняется.'],
    union: ['js_ops_err_union', 'В режиме двух топов клипы можно только удалять.'],
    sequential_replace: ['js_ops_err_sequential', 'В режиме «подряд» части не заменяются — дорежьте следующие.'],
    single_clip: ['js_ops_err_single_clip', 'Это нарезка готового клипа: других моментов у неё нет.'],
    clip_not_found: ['js_ops_err_not_found', 'Клип не найден — возможно, он уже удалён.'],
    // P 12f8a22: файлы прогона уже удаляются по сроку хранения.
    run_expired: ['js_ops_err_expired', 'Срок хранения файлов прогона истёк.'],
    clip_busy: ['js_ops_err_clip_busy', 'Этот клип уже заменяется.'],
    moment_unavailable: ['js_ops_err_moment', 'Этот момент уже занят — выберите другой.'],
    queue: ['js_ops_err_queue', 'Очередь недоступна — попробуйте чуть позже.'],
  }
  const [key, text] = known[d.code as string] || ['js_ops_err', 'Не получилось — попробуйте ещё раз.']
  return texts.say(key, text)
}
