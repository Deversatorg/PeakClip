import type { Say } from './tabSummary'

/* Тексты отказов работы с клипом (порция 5.6.2).

   «Ошибка вшивания: HTTP 500» человеку, который правил название, не говорит
   ничего и не подсказывает, что делать. Код ответа переводится в понятную
   причину и понятное следующее действие; исходная строка остаётся в title. */

/** Ошибка запроса прожига, перерисовки или переключения версии. */
export interface WorkError {
  status?: number
  message?: string
  /** 'stuck' — ожидание упёрлось в предел, 'busy' и 'admission-busy' — очередь. */
  errorType?: string
}

/* Отказы работы с клипом, которые не зависят от действия (P fee811e, e929ede):
   лимит хранения, частые запросы, пауза пилота, мало места на сервере. */
export function workRefusalText(err: WorkError | null | undefined, say: Say): string | null {
  const status = err && err.status
  if (status === 402) return say('quota_storage_empty',
    'Лимит хранения готовых клипов исчерпан. Удалите старые нарезки или дождитесь их очистки.')
  if (status === 429) return say('js_ops_err_rate', 'Слишком часто — попробуйте через несколько минут.')
  if (status === 503 && err!.message === 'pilot_paused') return say('js_pilot_paused',
    'Новые задачи временно приостановлены. Готовые клипы и история доступны.')
  if (status === 503 && err!.message === 'disk_space_low') return say('js_disk_space_low',
    'На сервере мало свободного места. Новые задачи временно недоступны. Повторите позже.')
  return null
}

export function burnErrorText(err: WorkError | null | undefined, say: Say): string | undefined {
  const status = err && err.status
  const refusal = workRefusalText(err, say)
  if (refusal) return refusal
  // Ожидание упёрлось в предел (waitForRender): текст уже готов и переведён.
  if (err && err.errorType === 'stuck') return err.message
  if (err && err.errorType === 'busy' && status === 404) {
    return say('js_render_result_unavailable',
      'Не удалось найти результат перерисовки. Обновите страницу и проверьте, сохранился ли клип, прежде чем повторить запрос.')
  }
  if (err && status === 503 && (err.errorType === 'busy' || err.errorType === 'admission-busy')) {
    if (err.message === 'render_queue_full') return say('js_render_queue_full',
      'Очередь обработки клипов заполнена. Повторите через несколько минут.')
    if (err.message === 'render_already_queued') return say('js_render_already_queued',
      'У вас уже ожидает перерисовка клипа. Дождитесь её начала и повторите.')
    return say('js_render_queue_unavailable', 'Очередь обработки клипов временно недоступна. Повторите позже.')
  }
  if (status === 401) return say('auth_err_session_expired', 'Сессия закончилась — войдите заново')
  if (!status) return say('js_burn_err_net', 'не удалось связаться с сервером — проверьте, что он запущен.')
  // 400 приходит из проверок самого эндпоинта («название пустое», «путь за
  // пределами папки») — это уже осмысленный текст, пересказывать нечего.
  if (status === 400) return err!.message
  if (status === 404) {
    return say('js_burn_err_gone', 'файл клипа не найден — похоже, папку прогона уже очистили. Запустите нарезку заново.')
  }
  if (status >= 500) return say('js_burn_err_encode', 'сервер не смог перекодировать видео. Подробности — в журнале сервера.')
  return err!.message
}
