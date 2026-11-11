/* Тайм-код момента в исходном стриме — по нему клип находится в VOD.
   create_clips кладёт в event_time готовую метку вида "1:50:00", но CLI и
   старые прогоны отдают секунды, поэтому принимаем оба вида. Вынесено из
   legacy.js (этап 5, порция 5.4б): им подписаны и карточки, и ось графика. */
export function clock(value: unknown): string {
  if (typeof value === 'string' && value.indexOf(':') >= 0) return value
  const s = Math.max(0, Math.round(+(value as number) || 0))
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60
  const mm = h ? String(m).padStart(2, '0') : String(m)
  return (h ? h + ':' : '') + mm + ':' + String(r).padStart(2, '0')
}
