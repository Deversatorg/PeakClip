import { useI18n } from '../../useI18n'
import type { StatusPanelProps } from './StatusPanel'
import { isTerminalJob } from './jobStatus'
import { STREAM_END_LABELS, streamProgress } from './streamModel'
import './streamStatus.css'

function clock(value: number) {
  const seconds = Math.floor(Math.max(0, value))
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map((part, index) => index ? String(part).padStart(2, '0') : String(part)).join(':')
}

export function StreamStatus({ state, cancelling, onCancel, cancelError, watchEvent, onArchive,
  archiveBusy }: Pick<StatusPanelProps, 'state' | 'cancelling' | 'onCancel' | 'cancelError' | 'watchEvent'> & {
  onArchive?: () => void; archiveBusy?: boolean
}) {
  const { t, lang } = useI18n()
  const say = (key: string, ru: string, en: string) => t(key, lang === 'ru' ? ru : en)
  const progress = streamProgress(state.snapshot)
  const done = progress.stage === 'done' || isTerminalJob(state.status)
  const finishing = !done && (cancelling || progress.stage === 'finishing' || state.status === 'publishing')
  const reason = progress.end_reason || 'watcher_lost'
  const labels = STREAM_END_LABELS[reason] || STREAM_END_LABELS.watcher_lost!
  const headline = done ? say('stream_end_' + reason, ...labels)
    : finishing ? say('stream_finishing', 'Завершаем клипы', 'Finishing clips')
      : state.status === 'queued' ? say('stream_connecting', 'Подключаемся к эфиру', 'Connecting to stream')
        : say('stream_watching', 'Ищем моменты в эфире', 'Finding live moments')
  const healthLabel = (value?: string) => value === 'ok' ? say('stream_ok', 'Подключён', 'Connected')
    : value === 'offline' ? say('stream_offline_state', 'Офлайн', 'Offline')
      : say('stream_reconnecting', 'Подключаемся', 'Connecting')
  const moments = progress.moments
  const elapsed = progress.broadcast_elapsed_s ?? progress.elapsed_s
  return <section id="status-section" className="panel status-panel" aria-label={say('stream_mode', 'Лайв', 'Live')}>
    <div className="panel__head">
      <h2 className="panel__title" aria-live="polite">{headline}</h2>
      {!done && onCancel && <button className="btn btn--sm btn--ghost" type="button" onClick={onCancel}
        disabled={finishing || watchEvent?.kind === 'gone'}>
        {say('stream_stop', 'Закончить поиск моментов', 'Stop finding moments')}
      </button>}
    </div>
    <div className="status-body stream-status">
      <dl className="stream-status__facts">
        {elapsed != null && !done && <div><dt>{say('stream_on_air', 'В эфире', 'On air')}</dt><dd>{clock(elapsed)}</dd></div>}
        {!done && <div><dt>{say('stream_message_rate', 'Сообщений в минуту', 'Messages per minute')}</dt><dd>{progress.messages_per_minute ?? 0}</dd></div>}
        {!done && <div><dt>{say('stream_source', 'Источник', 'Source')}</dt><dd>{healthLabel(progress.source)}</dd></div>}
        {!done && <div><dt>{say('stream_chat', 'Чат', 'Chat')}</dt><dd>{healthLabel(progress.chat)}</dd></div>}
        {progress.quality && <div><dt>{say('stream_quality', 'Качество эфира', 'Stream quality')}</dt>
          <dd>{progress.quality.height}p{progress.quality.fps ? ' · ' + progress.quality.fps + ' fps' : ''}</dd></div>}
      </dl>
      {progress.quality?.reason === 'no_eligible_1080p' && <p className="hint">
        {say('stream_quality_fallback', 'Источник не отдаёт 1080p H.264 в пределах 10 Мбит/с.',
          'The source has no 1080p H.264 rendition within 10 Mbps.')}</p>}
      {progress.disk_low && <p role="status">{say('stream_disk_low', 'Запись приостановлена: мало места на диске.',
        'Recording paused because disk space is low.')}</p>}
      <dl className="stream-status__facts">
        <div><dt>{say('stream_found', 'Найдено', 'Found')}</dt><dd>{moments?.found ?? 0}</dd></div>
        <div><dt>{say('stream_cutting', 'Режется', 'Cutting')}</dt><dd>{moments?.cutting ?? 0}</dd></div>
        <div><dt>{say('stream_ready', 'Готово', 'Ready')}</dt><dd>{moments?.ready ?? 0}</dd></div>
        <div><dt>{say('stream_skipped', 'Пропущено', 'Skipped')}</dt><dd>{moments?.skipped ?? 0}</dd></div>
      </dl>
      {cancelError && <p role="alert">{cancelError}</p>}
      {watchEvent?.kind === 'offline' && <p role="status">{say('stream_connection_lost', 'Восстанавливаем связь с сервером.',
        'Reconnecting to the server.')}</p>}
      {watchEvent?.kind === 'gone' && <p role="status">{say('stream_gone', 'Сессия больше недоступна.',
        'This session is no longer available.')}</p>}
      {state.status === 'done' && progress.archive?.url && onArchive &&
        <button className="btn btn--sm" type="button" onClick={onArchive} disabled={archiveBusy}>
          {say('stream_cut_archive', 'Нарезать ещё и запись эфира?', 'Also cut the stream recording?')}
        </button>}
    </div>
  </section>
}
