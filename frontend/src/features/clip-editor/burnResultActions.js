/** Distribute one render result across the card and its stores. The page
 * supplies effects tied to the current job, deck and export controls. */
export function applyBurnResultToCard(card, data, newTitle, tr, port) {
  const field = card.querySelector('.clip__title-input')
  if (card.dataset) card.dataset.settling = '1'
  const links = port.updateClipFileLinks(card, {
    ...(port.isNonEmptyString(data.url) ? { wideUrl: data.url } : {}),
    ...(port.isNonEmptyString(data.vertical_url) ? { verticalUrl: data.vertical_url } : {}),
    ...(port.isNonEmptyString(data.subtitle_url) ? { subtitleUrl: data.subtitle_url } : {}),
  })
  if (field) {
    if (newTitle && typeof newTitle === 'string' && port.clipTitle(card).trim() !== newTitle)
      port.setClipTitle(card, newTitle)
    if (!port.isValidClipUrl(links?.wideUrl)) port.recoverClipUrl(card)
  }
  card.dataset.touched = '1'
  port.syncTileTitle(card)
  if (data.restored) port.unmarkTileBurned(card)
  else port.markTileBurned(card, tr)

  if (data.versions) port.setClipVersions(card, data.versions, data.active_version || data.version_id)
  port.syncRestore(card, data)
  port.applyClipMediaResult(card, data, links, port.applyColorPreview)
  const activeCta = (port.isNonEmptyString(data.vertical_url) && data.vertical_url)
    || (port.isNonEmptyString(data.url) && data.url)
    || (links && (links.verticalUrl || links.wideUrl))
  const vertical = !!(links?.verticalUrl && activeCta === links.verticalUrl)
    || (!links?.verticalUrl && card.classList?.contains?.('clip--v'))
  if (activeCta) port.setCardMediaView?.(card, {
    isVertical: vertical, activeUrl: activeCta, wideUrl: links?.wideUrl,
  })
  port.settleFootage(card, data)
  if (data.restored) port.clearClipPicks(card)
  if (card.dataset.words && data.versions && field) {
    const burned = port.burnedSubtitles(data.versions)
    if (burned) port.subtitleStates.applyVersion(field.dataset.clipId, burned)
  }
  if (card.dataset) delete card.dataset.settling
  port.markBaked(card)

  if (activeCta) port.exportUiStore.setLink(card.dataset.clipKey, activeCta,
    vertical ? '9:16' : '16:9')
  port.renderExportControls(card)

  const status = card.querySelector('.clip__title-status')
  if (status && !(card.dataset && card.dataset.burning)
      && !card.querySelector('.clip__ver:disabled')) {
    status.textContent = data.restored
      ? port.t(tr, 'js_restored_twin', '✓ Обновлено: во второй карточке вернули исходное видео')
      : port.t(tr, 'js_burned_twin', '✓ Обновлено: заголовок вшит во второй карточке')
    status.className = 'clip__title-status is-success'
  }
}
