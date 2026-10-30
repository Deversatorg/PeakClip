import type { HealthState } from './healthStore'

type Translate = (key: string, fallback: string) => string

/** Почему запуск закрыт (P e929ede/ade7c18/542d7c5). Пока здоровье
 * неизвестно (первый ответ в пути), причины нет: кнопка просто ждёт. */
export function healthNotice(health: HealthState, t: Translate): string | null {
  if (health.status === 'paused')
    return t('js_pilot_paused', 'Новые задачи временно приостановлены. Готовые клипы и история доступны.')
  if (health.status !== 'unavailable' && health.status !== 'unconfirmed') return null
  // Список недостающих программ сервер отдаёт только владельцу машины и администратору.
  const missing = health.data?.missing_tools
  return Array.isArray(missing)
    ? 'Не хватает инструментов: ' + missing.join(', ') + '. Пересоберите образ: docker compose up --build'
    : 'Сервис сейчас не может нарезать клипы. Мы уже знаем об этом — попробуйте позже.'
}
