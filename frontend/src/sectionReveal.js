/* Разделы страницы с классом reveal проявляются один раз, когда доходят до
   экрана (index.css, раздел MOTION: без класса in блок прозрачен).

   Класс in раньше ставил код редактора клипов. Редактор на главной грузится
   только с заданием, и гость без задания видел на месте «Как это работает» и
   «Видео на выходе» пустой экран. Поэтому проявление принадлежит приложению:
   оно взводится в main.jsx и живёт, пока открыта вкладка.

   Проверка — простое сравнение на прокрутке, а не IntersectionObserver, как и
   прежде: анимация не должна стать причиной, по которой блок остался
   невидимым. Блоки не перечисляются заранее: ленивая форма запуска и другие
   страницы добавляют свои позже, и наблюдатель DOM зовёт ту же проверку.

   При сниженной анимации блоки видны и без класса — здесь делать нечего. */

export function startSectionReveal() {
  if (typeof window === 'undefined') return () => {};
  if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return () => {};

  let stopped = false;
  let queued = false;
  function check() {
    queued = false;
    if (stopped) return;
    const line = window.innerHeight * 0.92;
    document.querySelectorAll('.reveal:not(.in)').forEach((block) => {
      if (block.getBoundingClientRect().top < line) block.classList.add('in');
    });
  }
  function onTick() {
    if (queued || stopped) return;
    queued = true;
    requestAnimationFrame(check);
  }

  window.addEventListener('scroll', onTick, { passive: true });
  window.addEventListener('resize', onTick);
  const added = 'MutationObserver' in window ? new MutationObserver(onTick) : null;
  if (added) added.observe(document.body, { childList: true, subtree: true });
  onTick();

  return () => {
    stopped = true;
    window.removeEventListener('scroll', onTick);
    window.removeEventListener('resize', onTick);
    if (added) added.disconnect();
  };
}
