/* Коды отказов работы с медиа — человеческим текстом (P workErrorMessage:
   e929ede, e736932, 5e1a19d). Строка, которая не код, — уже текст сервера;
   остальное — запасной текст вызывающего. */

type Translate = (key: string, fallback: string) => string

const CODES: Record<string, [string, string]> = {
  pilot_paused: ['js_pilot_paused', 'Новые задачи временно приостановлены. Готовые клипы и история доступны.'],
  disk_space_low: ['js_disk_space_low', 'На сервере мало свободного места. Новые задачи временно недоступны. Повторите позже.'],
  footage_busy: ['js_footage_busy', 'Сейчас готовятся другие ролики. Повторите через несколько минут.'],
  footage_render_busy: ['js_footage_render_busy',
    'Этот файл используется при обработке клипа. Дождитесь её завершения и повторите удаление.'],
  render_queue_full: ['js_render_queue_full', 'Очередь обработки клипов заполнена. Повторите через несколько минут.'],
  render_already_queued: ['js_render_already_queued', 'У вас уже ожидает перерисовка клипа. Дождитесь её начала и повторите.'],
  render_queue_unavailable: ['js_render_queue_unavailable', 'Очередь обработки клипов временно недоступна. Повторите позже.'],
}

export function workRefusalMessage(detail: unknown, t: Translate, fallback: string): string {
  if (typeof detail === 'string' && Object.hasOwn(CODES, detail)) {
    const [key, text] = CODES[detail]!
    return t(key, text)
  }
  return typeof detail === 'string' && detail ? detail : fallback
}

/** Код, а не текст сервера: такой отказ стоит показать вместо общего «не вышло». */
export const isWorkRefusalCode = (detail: unknown): boolean =>
  typeof detail === 'string' && Object.hasOwn(CODES, detail)
