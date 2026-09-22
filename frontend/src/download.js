/* Принудительное скачивание медиафайла.
   В современных браузерах атрибут `download` у тегов <a> игнорируется для
   cross-origin ссылок (например, MinIO на отдельном порту/домене), из-за чего
   браузер открывал видео в новой вкладке.

   Загрузка через blob() переносит файл в контекст текущей страницы и создаёт
   same-origin blob:-ссылку, которая 100% заставляет браузер скачать файл.
*/
export async function forceDownload(url, filename = 'clip.mp4') {
  if (!url) return false;
  try {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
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
    console.warn('Direct blob download failed, falling back to direct link:', err);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename || 'clip.mp4';
    a.target = '_blank';
    document.body.appendChild(a);
    a.click();
    a.remove();
    return false;
  }
}
