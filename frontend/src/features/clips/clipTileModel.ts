import { mediaUrl } from '../../shared/api/clipUrls'
import { clock } from '../../shared/format/clock'
import { RANK_SRC, isNativeVertical } from '../clip-editor/clipCardModel'
import { clipServerKey } from './clipRules'
import { fileIdOf, type Clip, type DeckClip } from './deckModel'

/* Плитка не повторяет контролы карточки: она показывает кадр, место, тайм-код,
   длину и название, по которым человек выбирает следующий клип. Кадр не
   проигрывается по наведению: видео грузится при появлении плитки на экране. */
export function clipTileModel(c: Clip, i: number, tr: Record<string, string>, wantVertical: boolean,
  domKey = String(i), opts: DeckClip['opts'] = {}) {
  const t = (key: string, fallback: string) => tr[key] !== undefined ? tr[key] : fallback
  const hero = opts.hero !== undefined ? opts.hero : i === 0
  const wide = mediaUrl(c.url)
  const vert = mediaUrl(c.vertical_url)
  const vertical = !!vert || isNativeVertical(c)
  const title = c.title || c.clip || ''
  const sourceName = opts.source ? t('js_rank_src_' + opts.source, RANK_SRC[opts.source]!) : ''
  const rank = i + 1
  const rankLabel = sourceName
    ? `${sourceName}, ${t('js_rank', 'Место')} ${rank}`
    : `${t('js_rank', 'Место')} ${rank}`
  const label = (key: string, fallback: string) => t(key, fallback).replace('{rank}', rankLabel) +
    (title ? `. ${title}` : '')
  const marks: { kind?: string; text: string; title?: string }[] = []
  if (opts.twin) marks.push({ text: t('js_also_in_' + opts.twin.source,
    opts.twin.source === 'ml' ? 'Также в топе ML' : 'Также в топе чата') })
  if (wantVertical && !vertical) marks.push({ kind: 'warn', text: t('js_vert_failed', '9:16 не вышло') })
  if (c.added_by === 'extend') marks.push({ kind: 'new', text: t('js_clip_new', 'Новый') })
  if (c.already_from_live === true) marks.push({ text: t('stream_already_cut', 'Уже есть из лайва') })
  if (c.weak) marks.push({
    text: t('js_clip_weak', 'Момент слабее'),
    title: t('js_clip_weak_h', 'Сильные моменты прогона закончились — этот нашёлся повторным поиском'),
  })
  return {
    domKey, serverKey: clipServerKey(c) || '', hero, vertical,
    mainUrl: (vert || wide) + '#t=0.1', fileId: fileIdOf(c), rank, title,
    eventTime: clock(c.event_time), duration: String(c.duration_s),
    secondsLabel: t('js_sec', 'с'), sourceName, marks,
    openLabel: label('js_tile_open', 'Открыть: {rank}'),
    replaceLabel: label('js_clip_replace_n', 'Заменить: {rank}'),
    deleteLabel: label('js_clip_delete_n', 'Удалить: {rank}'),
    labels: { rank: rankLabel, open: t('js_tile_open', 'Открыть: {rank}'),
      replace: t('js_clip_replace_n', 'Заменить: {rank}'), delete: t('js_clip_delete_n', 'Удалить: {rank}') },
    replaceTitle: t('js_clip_replace', 'Заменить клип'),
    deleteTitle: t('js_clip_delete', 'Удалить клип'),
  }
}
