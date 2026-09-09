/* Quick review uses the full cached file: expanding never starts a new download job. */
function bindTrainingPreview(video, controls, window) {
  let quick = true;
  let start = Number(window.start);
  let end = Number(window.end);
  const buttons = [...controls.querySelectorAll('[data-preview]')];
  const status = controls.querySelector('[data-preview-status]');

  function updateControls() {
    buttons.forEach(button => {
      button.setAttribute('aria-pressed', String((button.dataset.preview === 'quick') === quick));
    });
    status.textContent = quick
      ? `Короткий просмотр · ${Math.round((end - start) * 10) / 10} с. Нужен контекст? Открой полную версию.`
      : 'Полная версия · с начала момента. Оценивай событие, а не качество обрезки.';
  }

  function onMetadata() {
    if (!Number.isFinite(video.duration) || video.duration <= 0) return;
    end = Math.min(Number(window.end), video.duration);
    start = Math.max(0, Math.min(Number(window.start), end - Math.min(12, end)));
    video.currentTime = quick ? start : 0;
    updateControls();
  }

  function enforceWindow() {
    if (!quick || video.readyState < 1) return;
    if (video.currentTime < start) video.currentTime = start;
    if (video.currentTime >= end) {
      video.pause();
      if (video.currentTime > end) video.currentTime = end;
    }
  }

  video.addEventListener('loadedmetadata', onMetadata);
  video.addEventListener('timeupdate', enforceWindow);
  video.addEventListener('seeking', enforceWindow);
  video.addEventListener('play', () => {
    if (quick && (video.currentTime < start || video.currentTime >= end - 0.05)) {
      video.currentTime = start;
    }
  });
  video.addEventListener('error', () => {
    status.textContent = 'Видео не загрузилось. Не оценивай момент по отсутствующему превью.';
  });
  buttons.forEach(button => button.addEventListener('click', () => {
    quick = button.dataset.preview === 'quick';
    video.pause();
    if (video.readyState >= 1) video.currentTime = quick ? start : 0;
    updateControls();
    const playback = video.play();
    if (playback?.catch) playback.catch(() => {
      status.textContent = 'Нажми воспроизведение в плеере, чтобы начать просмотр.';
    });
  }));
  updateControls();
  if (video.readyState >= 1) onMetadata();
}

if (typeof module !== 'undefined') module.exports = {bindTrainingPreview};
