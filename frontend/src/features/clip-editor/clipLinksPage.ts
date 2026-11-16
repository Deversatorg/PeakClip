/* Ссылки и название карточки: хранилища остаются источником истины, а поле
   названия и ссылки в разметке поддерживают старые обработчики до 6.6г. */

// Вход карточки и его dataset в старом коде бывают неполными или повреждёнными.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Loose = any

export function storeClipDataPage(c: Loose, i: Loose, runId: Loose,
  store: Loose, currentRun: Loose, mediaUrl: (url: Loose) => Loose,
  write: (store: Loose, c: Loose, i: Loose, runId: Loose, currentRun: Loose, mediaUrl: (url: Loose) => Loose) => void) {
  write(store, c, i, runId, currentRun, mediaUrl)
}

export function clipTitlePage(card: Loose, store: Loose): string {
  const key = card?.dataset?.clipKey
  if (key && store.has(key)) return store.getSnapshot(key)
  const input = card?.querySelector?.('.clip__title-input')
  return input ? input.value : ''
}

export function setClipTitlePage(card: Loose, text: string, store: Loose): void {
  const key = card?.dataset?.clipKey
  if (key) store.set(key, text)
  const input = card?.querySelector?.('.clip__title-input')
  if (input && input.value !== text) input.value = text
}

export function clipTitleProfilePage(card: Loose, store: Loose): string {
  return store.getSnapshot(card?.dataset?.clipKey || '')
}

export function clipFileLinksPage(card: Loose, store: Loose): Loose {
  const input = card?.querySelector?.('.clip__title-input')
  const key = card?.dataset?.clipKey || input?.dataset?.clipId
  if (!key) return null
  const existing = store.get(key)
  if (existing) return existing
  return store.ensure(key, {
    wideUrl: input?.dataset?.url || '',
    originalUrl: input?.dataset?.origUrl || '',
    verticalUrl: input?.dataset?.vurl || '',
    subtitleUrl: input?.dataset?.sub || '',
  })
}

export function updateClipFileLinksPage(card: Loose, change: Loose, store: Loose,
  read: (card: Loose) => Loose): Loose {
  const input = card?.querySelector?.('.clip__title-input')
  const key = card?.dataset?.clipKey || input?.dataset?.clipId
  const next = key && read(card) ? store.patch(key, change) : null
  if (input && input.dataset) {
    if (Object.hasOwn(change, 'wideUrl')) input.dataset.url = next?.wideUrl ?? change.wideUrl
    if (Object.hasOwn(change, 'originalUrl')) input.dataset.origUrl = next?.originalUrl ?? change.originalUrl
    if (Object.hasOwn(change, 'verticalUrl')) input.dataset.vurl = next?.verticalUrl ?? change.verticalUrl
    if (Object.hasOwn(change, 'subtitleUrl')) input.dataset.sub = next?.subtitleUrl ?? change.subtitleUrl
  }
  return next
}

interface RecoverPorts {
  links: Loose
  update: (card: Loose, change: Loose) => Loose
  read: (card: Loose) => Loose
  twins?: (card: Loose) => Loose[]
  store: Loose
  runId: () => Loose
  storedClipUrl: (store: Loose, runId: Loose, candidateId: Loose, clipKey: Loose) => Loose
  validUrl: (url: Loose) => boolean
}

export function recoverClipUrlPage(card: Loose, ports: RecoverPorts): Loose {
  if (!card) return null
  const input = card.querySelector ? card.querySelector('.clip__title-input') : null

  // 1. The active file links are owned by the card store. The input's data
  // attributes remain a projection for handlers that have not moved yet.
  const links = ports.links.get(card.dataset?.clipKey || input?.dataset?.clipId || '')
  // Keep the old malformed-card failure boundary for the comparison stand.
  const projectedOriginal = input && input.dataset.origUrl
  const originalUrl = links?.originalUrl || projectedOriginal
  if (ports.validUrl(originalUrl)) {
    ports.update(card, { wideUrl: originalUrl })
    return originalUrl
  }

  // 2. Парная карточка того же момента (twinCards)
  const twins = typeof ports.twins === 'function' ? ports.twins(card) : []
  for (const twin of twins) {
    const twinInput = twin.querySelector ? twin.querySelector('.clip__title-input') : null
    if (twinInput) {
      const twinLinks = ports.read(twin)
      const twinUrl = ports.validUrl(twinLinks?.wideUrl) ? twinLinks.wideUrl : twinInput.dataset.url
      const twinOriginal = ports.validUrl(twinLinks?.originalUrl)
        ? twinLinks.originalUrl : twinInput.dataset.origUrl
      if (ports.validUrl(twinUrl)) {
        if (input) ports.update(card, { wideUrl: twinUrl })
        return twinUrl
      }
      if (ports.validUrl(twinOriginal)) {
        if (input) ports.update(card, { wideUrl: twinOriginal })
        return twinOriginal
      }
    }
  }

  // 3. Сохранённые данные прогона в CLIP_STORE, строго по (run_id, clip_id / candidate_id)
  const currentRun = ports.runId()
  const runId = (card.dataset && card.dataset.runId) || (input && input.dataset && input.dataset.runId) || currentRun || ''
  const candId = (card.dataset && card.dataset.candidate) || (input && input.dataset && input.dataset.candidateId) || null
  const clipKey = (card.dataset && card.dataset.clipKey) || (input && input.dataset && input.dataset.clipId) || null

  const stored = ports.storedClipUrl(ports.store, runId, candId, clipKey)
  if (stored !== null) {
    if (input) ports.update(card, { wideUrl: stored })
    return stored
  }

  // 4. The extra file links are a React projection of clipFileLinksStore.
  if (card.querySelectorAll) {
    const files169 = card.querySelectorAll('.clip__files a')
    for (const a of files169) {
      if (a.textContent && a.textContent.includes('16:9')) {
        const href = a.getAttribute('href') || a.href
        if (ports.validUrl(href) && !href.includes('_vertical')) {
          if (input) ports.update(card, { wideUrl: href })
          return href
        }
      }
    }
  }

  // Если достоверную исходную ссылку восстановить нельзя, не угадываем её.
  return null
}
