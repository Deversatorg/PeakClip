import { expect, it } from 'vitest'
import { exportFilename } from './exportFilename'

it.each([
  ['  Момент  ', '/clips/video.mp4', 'Момент.mp4'],
  ['', '/clips/video.webm?token=1', 'clip.webm'],
  // Keep the legacy suffix rule, including URLs that end in a query value.
  [null, '/api/clips/source?clip=video.mp4', 'clip.mp4'],
  ['Title', '/clips/video.MP4#fragment', 'Title.MP4'],
  ['Title', '/clips/video', 'Title'],
])('names an export from %s and %s', (title, url, expected) => {
  expect(exportFilename(title, url)).toBe(expected)
})
