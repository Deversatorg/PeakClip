/* Запросы вкладки «Вставка», которые оркеструет legacy.js: подготовка ролика
   библиотеки и удаление своего ролика. Загрузка файла и ссылки живут в
   FootageUpload.jsx, список библиотеки — в footageCatalogController.

   Ответы сняты эталонами frontend/test/fixtures/api/m/footage/ и проверены в
   footageRequests.test.ts. Как и до выноса, причину отказа страница не
   показывает: на любой сбой у неё один текст, поэтому detail здесь не
   разбирается. Сбой сети в консоль не пишется — раньше не писался тоже. */

/** Ответ подготовки: ролик готов, или не вышло — по любой причине. */
export type FootagePrepareReply =
  | { kind: 'ready'; duration: unknown; hasAudio: boolean }
  | { kind: 'failed' }

export function footagePreparePath(id: string): string {
  return `/api/footage/${encodeURIComponent(id)}/prepare`
}

export function footageItemPath(id: string): string {
  return '/api/footage/' + encodeURIComponent(id)
}

/**
 * Подготовить ролик библиотеки (рабочая копия, длина, есть ли звук). Тело ответа
 * читается и у отказа — так было до выноса; не JSON — пустой объект. JSON
 * `null` у успешного ответа — сбой, как раньше (обращение к полю бросало).
 */
export async function prepareFootageItem(id: string): Promise<FootagePrepareReply> {
  try {
    const res = await fetch(footagePreparePath(id), { method: 'POST' })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) return { kind: 'failed' }
    return { kind: 'ready', duration: data.duration, hasAudio: !!data.has_audio }
  } catch {
    return { kind: 'failed' }
  }
}

/** Удалить свой ролик. true — сервер подтвердил; отказ и обрыв сети — false. */
export async function deleteFootageItem(id: string): Promise<boolean> {
  const res = await fetch(footageItemPath(id), { method: 'DELETE' }).catch(() => null)
  return !!res && res.ok
}
