import { footageCleanUrl } from '../../shared/media/footage'

/**
 * Clean 16:9 master for the manual crop editor. A local clip file has it as a
 * neighbour (*.clean.mp4) and keeps its cache-busting query. A storage-signed
 * link has no such neighbour: the master stays on the server disk and
 * GET /api/clips/source serves it, as for footage and «Скачать исходник».
 */
export function frameSourceUrl(wideUrl: string | null | undefined, version = ''): string {
  const url = String(wideUrl || '')
  if (!url) return ''
  if (footageCleanUrl(url)) return url.replace('.mp4', '.clean.mp4')
  let clip = url
  try {
    clip = decodeURI(url)
  } catch {
    // already plain
  }
  return '/api/clips/source?' + new URLSearchParams({ clip, target: 'horizontal', v: version }).toString()
}
