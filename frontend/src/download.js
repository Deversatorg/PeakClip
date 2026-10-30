/* Проверить доступность файла коротким GET Range и передать скачивание
   браузеру. У подписанного GET ссылка привязана к методу, поэтому HEAD
   не подходит. Тело ответа сразу отменяется: MP4 не попадает в память JS.
   Cross-origin имя задаёт Content-Disposition подписанной ссылки, а для
   локального исходника работает атрибут download. */
export async function forceDownload(url, filename = 'clip.mp4') {
  if (!url) return false;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5000);
  try {
    const res = await fetch(url, { headers: { Range: 'bytes=0-0' }, signal: controller.signal });
    // P 3ef4da0: сессия кончилась — окно входа, а не молчаливый отказ. Только
    // для своего API: чужое хранилище 401 о нашей сессии ничего не говорит.
    const requestUrl = new URL(url, window.location.href);
    const responseUrl = new URL(res.url || url, window.location.href);
    if (res.status === 401
      && requestUrl.origin === window.location.origin
      && requestUrl.pathname.startsWith('/api/')
      && responseUrl.origin === window.location.origin) {
      window.dispatchEvent(new CustomEvent('peakclip:need-account', { detail: { reason: 'download' } }));
      return false;
    }
    if (!res.ok) {
      console.warn(`Download refused: HTTP ${res.status}`);
      return false;
    }
    await res.body?.cancel();
  } catch (err) {
    // The check itself failed (CORS without Range, network, the 5 s timeout),
    // not the file: hand the link to the browser as before. Callers pass only
    // a fresh attachment link or a same-origin file here, so this never
    // navigates the editor to an inline video. A refusal above stays a refusal.
    console.warn('Download check failed, letting the browser download:', err);
  } finally {
    clearTimeout(timer);
    controller.abort();
  }
  openDirect(url, filename);
  return true;
}

function openDirect(url, filename) {
  const a = document.createElement('a');
  a.href = url;
  a.download = filename || 'clip.mp4';
  // Общий обработчик document перехватывает a[download]. Временная ссылка
  // уже прошла проверку и не должна снова вызывать startDownload.
  a.addEventListener('click', event => event.stopPropagation(), { once: true });
  document.body.appendChild(a);
  a.click();
  a.remove();
}
