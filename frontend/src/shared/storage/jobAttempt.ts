/* Попытка запуска в sessionStorage: защита от дублирования (P02).

   Запрос запуска может потеряться по дороге, хотя сервер его принял. Чтобы
   повтор с теми же настройками не завёл второе задание, попытка (адрес, тело и
   ключ идемпотентности) лежит в sessionStorage под именем владельца: тот же
   адрес и тело — тот же ключ, другое тело — новый. Снимается, когда исход ясен
   (jobs.ts): пришёл ответ с номером прогона или окончательный отказ (4xx кроме
   429). Ответ 2xx без номера прогона, 429, 5xx, обрыв и срок попытку оставляют:
   сервер мог принять задание, и повтор с тем же ключом вернёт то же.

   Формат прежний: ключ `peakclip:job-attempt:<аккаунт или anon>`, значение —
   JSON `{url, body, key}`. Старая и новая форма запуска читают одно и то же.
   Любой сбой хранилища (приватный режим, переполнение) молча пропускается:
   запуск идёт, просто без памяти о попытке. */

const PREFIX = 'peakclip:job-attempt:'

/** Одна попытка запуска. */
export interface JobAttempt {
  url: string
  body: string
  key: string
}

/** Имя записи в хранилище для владельца; без владельца (гость, сбой /api/auth/me) — `anon`. */
export function jobAttemptKey(actor?: string | null): string {
  return PREFIX + (actor || 'anon')
}

function newKey(): string {
  return typeof crypto !== 'undefined' && crypto.randomUUID
    ? crypto.randomUUID()
    : Math.random().toString(36).substring(2) + Date.now().toString(36)
}

/**
 * Попытка для этой пары адрес и тело: прежняя, если запись есть и совпадает, иначе
 * новая (чужая запись при этом стирается). Результат записывается в хранилище.
 */
export function takeJobAttempt(actor: string | null | undefined, url: string, body: string): JobAttempt {
  const storageKey = jobAttemptKey(actor)
  let attempt: JobAttempt | null = null
  try {
    attempt = JSON.parse(sessionStorage.getItem(storageKey) || 'null') as JobAttempt | null
  } catch {
    attempt = null
  }
  if (attempt && (attempt.url !== url || attempt.body !== body)) {
    try {
      sessionStorage.removeItem(storageKey)
    } catch {
      // Хранилище недоступно: запись просто останется, запуск не страдает.
    }
    attempt = null
  }
  attempt = attempt || { url, body, key: newKey() }
  try {
    sessionStorage.setItem(storageKey, JSON.stringify(attempt))
  } catch {
    // Квота или приватный режим: попытку не запомнить, запуск идёт без неё.
  }
  return attempt
}

/** Снять попытку владельца: исход запуска ясен, следующий запуск начнёт с нового ключа. */
export function clearJobAttempt(actor?: string | null): void {
  try {
    sessionStorage.removeItem(jobAttemptKey(actor))
  } catch {
    // Хранилище недоступно.
  }
}
