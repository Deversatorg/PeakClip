import type { ClipLinks } from './titleBurn'

type Card = HTMLElement

export interface TitleBurnPayloadSources {
  validUrl(url: unknown): boolean
  profile(card: Card): string | null | undefined
  style(key: string | undefined): unknown
  grade(key: string | undefined): unknown
  music(card: Card): Promise<unknown>
  footage(card: Card): unknown
  subtitles(card: Card): unknown
}

/** Build the render request in the same order as the page's editor controls.
 * The title profile is read again after music resolves: it may change while
 * that asynchronous lookup is in flight. */
export function createTitleBurnPayload(sources: TitleBurnPayloadSources) {
  return async (card: Card, { clipUrl, links, title }: {
    clipUrl: string; links: ClipLinks | null | undefined; title: string
  }) => ({
    clip_url: decodeURI(clipUrl),
    vertical_url: sources.validUrl(links?.verticalUrl) ? decodeURI(links!.verticalUrl as string) : null,
    subtitle_url: sources.validUrl(links?.subtitleUrl) ? decodeURI(links!.subtitleUrl as string) : null,
    new_title: title,
    subtitle_style: sources.profile(card) || 'tiktok_classic',
    title_style: sources.style(card.dataset.clipKey),
    color_grade: sources.grade(card.dataset.clipKey),
    music: await sources.music(card),
    footage: sources.footage(card),
    subtitles: sources.subtitles(card),
    title_profile: sources.profile(card) || null,
  })
}
