/* Принудительное скачивание медиафайла.
   В современных браузерах атрибут `download` у тегов <a> игнорируется для
   cross-origin ссылок (например, MinIO на отдельном порту/домене), из-за чего
   браузер открывал видео в новой вкладке.

   Загрузка через blob() переносит файл в контекст текущей страницы и создаёт
   same-origin blob:-ссылку, которая 100% заставляет браузер скачать файл.

   Возвращает false, если файл не получен: тогда вызывающий говорит об этом
   словами. Сервер, ответивший отказом (истёкшая подпись — 403 с XML
   хранилища, нет исходника — 404, кончилась сессия — 401), — это именно
   такой случай: раньше ссылка открывалась в новой вкладке и показывала
   человеку этот XML или JSON. Запасная ссылка в новой вкладке осталась
   только для сбоя самого запроса (CORS, сеть): файл там, скорее всего, есть.
*/
export async function forceDownload(url, filename = 'clip.mp4') {
  if (!url) return false;
  let res;
  try {
    res = await fetch(url);
  } catch (err) {
    console.warn('Direct blob download failed, falling back to direct link:', err);
    openDirect(url, filename);
    return true;
  }
  if (!res.ok) {
    console.warn(`Download refused: HTTP ${res.status}`);
    return false;
  }
  try {
    const blob = await res.blob();
    const objectUrl = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = objectUrl;
    a.download = filename || 'clip.mp4';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(objectUrl), 4000);
    return true;
  } catch (err) {
    // Обрыв посреди тела: сам файл по ссылке есть, отдаём её браузеру.
    console.warn('Blob read failed, falling back to direct link:', err);
    openDirect(url, filename);
    return true;
  }
}

function openDirect(url, filename) {
  const a = document.createElement('a');
  a.href = url;
  a.download = filename || 'clip.mp4';
  a.target = '_blank';
  document.body.appendChild(a);
  a.click();
  a.remove();
}
