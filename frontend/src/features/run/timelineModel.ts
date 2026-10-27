export type Segment = { start: number; end: number; index: number }

export const formatTimelineTime = (seconds: number): string => {
  const value = Math.max(0, Math.round(seconds || 0))
  return [Math.floor(value / 3600), Math.floor(value % 3600 / 60), value % 60]
    .map(part => String(part).padStart(2, '0')).join(':')
}

export function timelineSegments(start: number, duration: number, count: number, length: number): Segment[] {
  const result: Segment[] = []
  let cursor = Math.max(0, start)
  const limit = duration > 0 ? duration : Infinity
  for (let index = 1; index <= Math.max(1, Math.min(20, Math.floor(count || 1))); index++) {
    if (cursor >= limit) break
    const end = Math.min(cursor + Math.max(5, length || 45), limit)
    result.push({ start: cursor, end, index })
    cursor = end
  }
  return result
}
