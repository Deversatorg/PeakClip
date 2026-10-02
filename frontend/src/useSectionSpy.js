import { useEffect, useState } from 'react';

/* Какой раздел главной сейчас перед глазами.

   Раздел считается текущим, когда пересекает узкую полосу чуть выше середины
   экрана (от 40% до 45% высоты). Не верх экрана: там висит липкая шапка, и
   раздел «становился бы текущим» ещё под ней, раньше, чем его видно. Не весь
   экран: тогда текущими оказывались бы два соседних раздела сразу, и
   подсветка прыгала бы между ними.

   Если полосу не пересекает ни один из разделов (первый экран, форма запуска),
   текущего нет — ссылки шапки не подсвечены, и это правда: человек не в
   разделе, на который они ведут. */
const BAND = '-40% 0px -55% 0px';

export function useSectionSpy(ids, enabled) {
  const [active, setActive] = useState(null);
  const key = ids.join('|');

  useEffect(() => {
    if (!enabled || typeof IntersectionObserver === 'undefined') return undefined;
    const order = key.split('|');
    const nodes = order.map((id) => document.getElementById(id)).filter(Boolean);
    if (!nodes.length) return undefined;

    // Наблюдатель сообщает только об изменившихся разделах, поэтому состояние
    // всех разделов копится здесь. Если полосу задели два раздела на стыке,
    // текущим считается верхний: к нему человек ещё не долистал до конца.
    const inBand = new Map();
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => inBand.set(entry.target.id, entry.isIntersecting));
      setActive(order.find((id) => inBand.get(id)) || null);
    }, { rootMargin: BAND });
    nodes.forEach((node) => observer.observe(node));
    return () => observer.disconnect();
  }, [enabled, key]);

  // Вне главной разделов нет, и прошлое значение не должно подсвечивать
  // ссылку на странице, где этого раздела не существует.
  return enabled ? active : null;
}
