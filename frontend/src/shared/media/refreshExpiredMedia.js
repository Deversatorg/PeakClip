/* Refresh a signed video URL after it expires. Both card players and deck
   previews use this path, so one capture listener serves both React views. */
export function refreshExpiredMedia(event, { VideoElement = HTMLVideoElement, request = fetch } = {}) {
  const player = event.target;
  if (!(player instanceof VideoElement)) return;
  const fileId = player.dataset.fileId;
  if (!fileId || player.dataset.refreshed === '1') return;
  player.dataset.refreshed = '1';
  const at = player.currentTime || 0;
  request('/api/clips/' + encodeURIComponent(fileId) + '/url')
    .then((response) => {
      if (response.ok) return response.json();
      delete player.dataset.refreshed;
      return null;
    })
    .then((data) => {
      if (!data || !data.url) {
        delete player.dataset.refreshed;
        return;
      }
      const clearRefreshMark = () => { delete player.dataset.refreshed; };
      const clearOnLoad = () => {
        player.removeEventListener('error', clearOnError);
        clearRefreshMark();
      };
      const clearOnError = () => {
        player.removeEventListener('loadeddata', clearOnLoad);
        clearRefreshMark();
      };
      player.addEventListener('loadeddata', clearOnLoad, { once: true });
      player.addEventListener('error', clearOnError, { once: true });
      player.src = data.url + '#t=' + Math.max(0.1, at);
    })
    .catch(() => { delete player.dataset.refreshed; });
}
