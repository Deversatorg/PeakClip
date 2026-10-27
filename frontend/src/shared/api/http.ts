/* Общее для запросов к серверу из shared/api.

   Два помощника, которые нужны каждому модулю маршрутов: отправить запрос так,
   чтобы сбой сети не ронял страницу, и прочитать тело ответа, которому не
   страшен ответ не в JSON (прокси, пустое тело, обрыв на середине). Что значит
   статус и что делать дальше, решает сам модуль маршрута. Без DOM и без
   глобалов страницы: только fetch и console. */

/**
 * Отправить запрос, не роняя страницу. request вызывается уже внутри try: то,
 * что бросит сборка запроса (адрес, заголовки, тело), ловится так же, как обрыв
 * сети. Любой сбой пишется в консоль под своим заголовком, ответа нет — null.
 */
export async function tryFetch(failed: string, request: () => Promise<Response>): Promise<Response | null> {
  try {
    return await request()
  } catch (e) {
    console.error(failed, e)
    return null
  }
}

/**
 * Тело ответа как JSON. Ответа нет (null), тело пустое или не JSON — null:
 * страницу не роняет ни то, ни другое. JSON `null` даёт тот же null, вызывающему
 * они не нужны по отдельности.
 */
export async function readJson(res: Response | null): Promise<unknown> {
  try {
    return res ? await res.json() : null
  } catch {
    return null
  }
}
