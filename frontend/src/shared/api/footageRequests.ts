/* Запросы вкладки «Вставка», которые оркеструет footageFileActions: подготовка ролика
   библиотеки и удаление своего ролика. Загрузка файла и ссылки живут в
   FootageUpload.jsx, список библиотеки — в footageCatalogController.

   Ответы сняты эталонами frontend/test/fixtures/api/m/footage/ и проверены в
   footageRequests.test.ts. Код отказа (пауза, занятые ролики, файл в
   обработке) отдаётся вызывающему: страница объясняет его, как P (e736932,
   5e1a19d); на остальное у неё один текст. Сбой сети в консоль не пишется. */

/** Ответ подготовки: ролик готов, или не вышло — по любой причине. */
export type FootagePrepareReply =
  | { kind: 'ready'; duration: unknown; hasAudio: boolean }
  | { kind: 'failed'; detail?: unknown }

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
    if (!res.ok) return { kind: 'failed', detail: data?.detail }
    return { kind: 'ready', duration: data.duration, hasAudio: !!data.has_audio }
  } catch {
    return { kind: 'failed' }
  }
}

/** Удалить свой ролик. ok — сервер подтвердил; detail — код отказа, если он был. */
export async function deleteFootageItem(id: string): Promise<{ ok: boolean; detail?: unknown }> {
  const res = await fetch(footageItemPath(id), { method: 'DELETE' }).catch(() => null)
  if (!res) return { ok: false }
  if (res.ok) return { ok: true }
  const data = await res.json().catch(() => null) as { detail?: unknown } | null
  return { ok: false, detail: data?.detail }
}
