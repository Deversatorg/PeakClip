/* Правила набора клипов: ключи клипов, что с набором можно делать и заготовки
   дорезки.

   Только чистые функции — без DOM и глобалов. Состояние страницы (прогон,
   списки удаляемых клипов, дорезка) читает legacy.js: clipHidden, manageAllowed,
   extendAllowed, replaceAllowed, extensionBusy и pendingTiles там — тонкие
   обёртки с прежними именами. Что читается лишь по ходу дела, сюда приходит
   функцией: колода на странице, список незаконченных операций, перевод,
   разбор клипа. Не нужное при раннем выходе не вызывается — как не
   вызывалось, пока всё считалось в одном месте. */

/** Клип в той части, которую читают правила набора. */
export interface ClipKeys {
  /** Ключ клипа на сервере. */
  uid?: string
  /** Имя файла; у прогонов до uid он же ключ на сервере. */
  clip?: string
  /** Один на весь прогон у каждого момента. */
  candidate_id?: string
  url?: string
  vertical_url?: string
}

/** Набор ключей вида «прогон:ключ» (Map и Set страницы подходят как есть). */
export interface KeySet {
  has(key: string): boolean
}

/** Что страница знает о прогоне: от этого зависит, что можно делать с набором. */
export interface RunFacts {
  /** SERVICE_MODE: аккаунты и база есть, удалять есть где. */
  serviceMode: boolean
  /** RUN_SETTLED: прогон закончен, набор больше не пополняется. */
  settled: boolean
  /** RUN_COMPARISON: слепое сравнение, оценка идёт по всему набору. */
  comparison: boolean
  /** CURRENT_JOB: прогон на странице. */
  job: string | null
  /** RUN_UNION: два топа, набор только уменьшается. */
  union: boolean
  /** RUN_SINGLE: готовый Twitch Clip, клип один. */
  single: boolean
  /** RUN_SEQUENTIAL: «подряд», части идут по порядку. */
  sequential: boolean
  /** Колода клипов на странице ($('clipDeck')); в окне из истории её нет. */
  deck(): unknown
}

/** Дорезка прогона в той части, которую читают правила. */
export interface ExtensionStatus {
  status?: string
}

/** Операция дорезки: добавление или замена, с состоянием на сервере. */
export interface ExtensionOp {
  id: string
  op: string
  state: string
}

/** Заготовка добавления в конце колоды. */
export interface PendingTile {
  key: string
  sig: string
  html: string
}

/** Что нужно заготовкам от страницы. */
export interface PendingTileReaders {
  /** Незаконченные операции дорезки (openOps в legacy.js). */
  openOps(): readonly ExtensionOp[]
  /** Клип снят вертикально (isNativeVertical в legacy.js). */
  isNativeVertical(clip: ClipKeys): boolean
  /** Подпись заготовки: режется сейчас или ждёт очереди. */
  label(working: boolean): string
  /** Экранирование для разметки (esc в legacy.js). */
  esc(text: unknown): string
}

/** Ключ клипа на сервере: uid, у прогонов до него — имя файла (jobs/clip_files). */
export function clipServerKey(c: ClipKeys | null | undefined): string {
  return (c && (c.uid || c.clip)) || ''
}

/**
 * Клип убран из набора: ждёт срока удаления или уже удалён на сервере. Ключи —
 * «прогон:ключ», поэтому тот же клип в другом прогоне не прячется.
 */
export function clipHidden(
  c: ClipKeys | null | undefined,
  job: string | null,
  pending: KeySet,
  gone: KeySet,
): boolean {
  const key = clipServerKey(c)
  if (!key || !job) return false
  const pkey = job + ':' + key
  return pending.has(pkey) || gone.has(pkey)
}

/**
 * Ключ карточки в DOM. Порядковый номер для этого не годится: клипы приходят
 * по одному и отсортированы по силе всплеска, поэтому новый сильный момент
 * сдвигает все индексы — а на индексах висят id полей и записи в titleStyles.
 * Ключ ведётся от candidate_id: у момента он один на весь прогон.
 */
export function clipDomKey(c: ClipKeys, fallback: number): string {
  const raw = c.candidate_id || c.clip || c.url || ''
  if (!raw) return 'i' + fallback
  let h = 5381
  for (let i = 0; i < raw.length; i++) h = ((h << 5) + h + raw.charCodeAt(i)) | 0
  return 'k' + (h >>> 0).toString(36)
}

/**
 * Удалять можно у сервиса, после конца прогона (итог прогона пишется целиком
 * и вернул бы удалённое), не в слепом сравнении и только на главной: в окне из
 * истории список прогона живёт в другом месте и не узнал бы об удалении.
 */
export function manageAllowed(run: RunFacts): boolean {
  return run.serviceMode && run.settled && !run.comparison && !!run.job && !!run.deck()
}

/**
 * Два топа — один пул в двух порядках: добавленный клип не вписать ни в один
 * из них. Поэтому там набор только уменьшается.
 */
export function extendAllowed(run: RunFacts): boolean {
  return manageAllowed(run) && !run.union && !run.single
}

/** «Подряд» — части записи по порядку, заменить часть другой нечем. */
export function replaceAllowed(run: RunFacts): boolean {
  return extendAllowed(run) && !run.sequential
}

export function extensionActive(ext: ExtensionStatus | null | undefined): boolean {
  return !!ext && (ext.status === 'queued' || ext.status === 'running')
}

/**
 * Дорезка занята: идёт сама или у неё есть несделанные операции. Операции
 * спрашиваются, только если дорезка не идёт.
 */
export function extensionBusy(
  ext: ExtensionStatus | null | undefined,
  openOps: () => readonly ExtensionOp[],
): boolean {
  return extensionActive(ext) || openOps().length > 0
}

/**
 * Заготовки добавлений в конце колоды. Ключ — id операции: клип придёт с
 * другим ключом (uid), и заготовка уйдёт сама, когда операция станет done.
 */
export function pendingTiles(
  clips: readonly ClipKeys[],
  run: RunFacts,
  read: PendingTileReaders,
): PendingTile[] {
  if (!manageAllowed(run)) return []
  const vertical = clips.filter((c) => c.vertical_url || read.isNativeVertical(c)).length * 2 > clips.length
  return read.openOps().filter((op) => op.op === 'add').map((op) => {
    const working = op.state === 'working'
    const label = read.label(working)
    return {
      key: 'op-' + op.id,
      sig: 'op|' + op.state,
      html: `<div class="cliptile cliptile--pending${working ? ' is-working' : ''}"
          data-clip-key="op-${read.esc(op.id)}" aria-busy="true">
          <span class="cliptile__frame cliptile__frame--${vertical ? 'v' : 'h'}">
            <span class="cliptile__spinner" aria-hidden="true"></span>
          </span>
          <span class="cliptile__body">
            <span class="cliptile__name">${read.esc(label)}</span>
          </span>
        </div>`,
    }
  })
}
