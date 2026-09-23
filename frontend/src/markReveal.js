/* Мазок маркера под подписью раздела прорисовывается, когда подпись впервые
   показалась на экране (стили — .eyebrow в index.css).

   Подписи появляются и исчезают вместе со страницами React и с разметкой
   legacy.js, поэтому их не перечисляют: наблюдатель изменений DOM замечает
   каждую новую подпись и ставит её под наблюдатель видимости. Увиденной
   подписи ставится data-seen — атрибут, а не класс: React переписывает
   className при перерисовке, и класс пропадал бы, а мазок гас обратно.

   Движение — единственное назначение этого файла, поэтому при сниженной
   анимации он не делает ничего: без класса marks-armed на <html> мазки
   просто нарисованы сразу. */

let armed = false;

export function armMarkReveal() {
  if (armed || typeof window === 'undefined') return;
  if (!('IntersectionObserver' in window) || !('MutationObserver' in window)) return;
  if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  armed = true;

  const watched = new WeakSet();
  const visibility = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (!entry.isIntersecting) return;
      entry.target.setAttribute('data-seen', '');
      visibility.unobserve(entry.target);
    });
  // Треть подписи — уже «показалась». Больший порог не срабатывал бы у
  // подписи, которую наполовину прячет край прокручиваемого блока.
  }, { threshold: 0.3 });

  const watch = (element) => {
    if (watched.has(element)) return;
    watched.add(element);
    visibility.observe(element);
  };
  const scan = (node) => {
    if (node.nodeType !== 1) return;
    if (node.matches('.eyebrow')) watch(node);
    node.querySelectorAll('.eyebrow').forEach(watch);
  };

  scan(document.body);
  new MutationObserver((records) => {
    records.forEach((record) => record.addedNodes.forEach(scan));
  }).observe(document.body, { childList: true, subtree: true });

  // Зовётся из main.jsx до первой отрисовки React: подписи первого экрана
  // с самого начала стоят без мазка и прорисовываются один раз. Из эффекта
  // Layout было бы поздно — эффект идёт после отрисовки, и мазок успевал
  // показаться, пропасть и прорисоваться заново.
  document.documentElement.classList.add('marks-armed');
}
