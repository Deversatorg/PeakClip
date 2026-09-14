import { useEffect, useState } from 'react';

/* Есть ли в этой сборке сервера лабораторная часть — обучение и слепое
   сравнение.

   Сервер отвечает на это полем `lab` в /api/health, и спрашивать надо именно
   его: в публичной сборке маршрутов лаборатории нет вообще (PEAKCLIP_LAB, см.
   app/settings.py). Показывать страницу, которой некуда ходить, — значит
   обещать раздел и отдать пустой экран с ошибкой в консоли.

   Запрос один на всю страницу: обещание живёт в модуле, поэтому шапка и
   маршрутизатор спрашивают вместе, а не дважды. Сервер не ответил — считаем,
   что лаборатории нет: пропавший раздел разработчик заметит сразу, а лишний
   раздел у постороннего человека не заметит никто. */
let pending = null;

function fetchLab() {
  if (!pending) {
    pending = fetch('/api/health')
      .then(response => (response.ok ? response.json() : null))
      .then(data => data?.lab === true)
      .catch(() => false);
  }
  return pending;
}

export function useLab() {
  // null — «ещё не знаем»: до ответа сервера ссылки не рисуются, чтобы они не
  // мигали и не исчезали на глазах.
  const [lab, setLab] = useState(null);

  useEffect(() => {
    let alive = true;
    fetchLab().then(value => { if (alive) setLab(value); });
    return () => { alive = false; };
  }, []);

  return lab;
}
