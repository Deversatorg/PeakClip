/* Часы вшивания (порция 5.6.2).

   Прожиг длинного клипа идёт десятками секунд. Неподвижное «Вшиваю…» за это
   время читается как зависшая страница, поэтому рядом идут часы.

   Строка статуса — живая область, и тикающие часы читалка объявляла бы раз в
   секунду поверх осмысленного. На время хода часов область замолкает, а
   итог — «вшито» или ошибка — озвучивается уже после их остановки.
   Возвращает остановку; звать её можно сколько угодно раз. */

export interface TickerClock {
  now(): number
  every(fn: () => void, ms: number): unknown
  stop(id: unknown): void
}

const realClock: TickerClock = {
  now: () => Date.now(),
  every: (fn, ms) => setInterval(fn, ms),
  stop: id => clearInterval(id as ReturnType<typeof setInterval>),
}

export function burnTicker(statusEl: HTMLElement | null | undefined, label: string, clock: TickerClock = realClock): () => void {
  if (!statusEl) return () => {}
  const wasLive = statusEl.getAttribute('aria-live') || 'polite'
  statusEl.setAttribute('aria-live', 'off')
  const started = clock.now()
  const paint = () => {
    const s = Math.floor((clock.now() - started) / 1000)
    statusEl.textContent = `${label} ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
  }
  paint()
  const id = clock.every(paint, 1000)
  let stopped = false
  return () => {
    if (stopped) return
    stopped = true
    clock.stop(id)
    statusEl.setAttribute('aria-live', wasLive)
  }
}
