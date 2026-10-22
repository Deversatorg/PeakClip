import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import SeqTimeline from './SeqTimeline'
import { formatTimelineTime, timelineSegments } from './timelineModel'
import { DEFAULT_FORM } from './formModel'

describe('sequential timeline', () => {
  it('formats time and clips the final segment to the video duration', () => {
    expect(formatTimelineTime(3661)).toBe('01:01:01')
    expect(timelineSegments(50, 120, 4, 45)).toEqual([{ start: 50, end: 95, index: 1 }, { start: 95, end: 120, index: 2 }])
  })

  it('updates controlled text and commits valid typed time', () => {
    const onChange = vi.fn()
    render(<SeqTimeline state={{ ...DEFAULT_FORM, seqStartText: '00:00:00' }} sourceInfo={{ duration: 600 }} loading={false} error={null} onChange={onChange} />)
    fireEvent.change(screen.getByLabelText('Старт'), { target: { value: '01:02' } })
    expect(onChange).toHaveBeenCalledWith({ seqStartText: '01:02' })
    fireEvent.blur(screen.getByLabelText('Старт'))
    expect(onChange).toHaveBeenCalledWith({ seqStart: 62, seqStartText: '00:01:02' })
  })

  it('uses a track click to change start and an empty response to show the load hint', () => {
    const onChange = vi.fn()
    const { rerender } = render(<SeqTimeline state={DEFAULT_FORM} sourceInfo={null} loading={false} error={null} onChange={onChange} />)
    expect(screen.getByText(/Вставь ссылку на YouTube-видео выше/)).toBeInTheDocument()
    rerender(<SeqTimeline state={DEFAULT_FORM} sourceInfo={{ duration: 100 }} loading={false} error={null} onChange={onChange} />)
    const track = document.getElementById('seqTrack')!
    vi.spyOn(track, 'getBoundingClientRect').mockReturnValue({ left: 10, right: 110, width: 100, top: 0, bottom: 10, height: 10, x: 10, y: 0, toJSON: () => ({}) })
    fireEvent.pointerDown(track, { clientX: 60, pointerId: 1 })
    expect(onChange).toHaveBeenCalledWith({ seqStart: 50, seqStartText: '00:00:50' })
  })
})
