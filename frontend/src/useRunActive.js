import { useEffect, useState } from 'react';

/* Идёт ли у человека нарезка — для точки «идёт нарезка» в шапке (план
   2026-10-07).

   Один источник на страницу, сколько бы мест шапки ни спрашивало: навигация
   и меню аккаунта видят одно и то же, и сервер получает один запрос, а не
   по запросу на каждого слушателя.

   Постоянного опроса нет. Сервер спрашивается при первом слушателе, при
   возвращении во вкладку и раз в 10 секунд — только пока прогон идёт: так
   замечается его конец, даже если главная закрыта. О старте и конце прогона,
   который ведёт эта же вкладка, главная сообщает событием peakclip:run, и
   точка меняется сразу, без ожидания такта. */

const RECHECK_MS = 10000;

let state = { active: false, jobId: null };
const listeners = new Set();
let timer = null;
let inFlight = null;
let requestVersion = 0;

function publish(next) {
  if (next.active === state.active && next.jobId === state.jobId) return;
  state = next;
  listeners.forEach((listener) => listener(state));
}

function schedule() {
  clearTimeout(timer);
  timer = null;
  if (!state.active || !listeners.size) return;
  timer = setTimeout(() => { if (!document.hidden) check(); else schedule(); }, RECHECK_MS);
}

function check() {
  if (inFlight) return inFlight;
  const version = ++requestVersion;
  const request = fetch('/api/jobs/active')
    .then((response) => (response.ok ? response.json() : null))
    .then((data) => {
      if (version !== requestVersion) return;
      const job = data && data.job;
      publish({ active: !!job, jobId: job ? job.job_id : null });
    })
    .catch(() => { /* сеть моргнула — оставляем, что было */ })
    .finally(() => {
      if (version !== requestVersion) return;
      inFlight = null;
      schedule();
    });
  inFlight = request;
  return request;
}

function onAccountChange(event) {
  // Account identity is part of the active-run response, even though both
  // header consumers stay enabled across a sign-out/sign-in transition.
  requestVersion += 1;
  inFlight = null;
  clearTimeout(timer);
  timer = null;
  publish({ active: false, jobId: null });
  if (event?.detail?.account) check();
}

function onRunEvent(event) {
  const detail = (event && event.detail) || {};
  publish({ active: !!detail.active, jobId: detail.active ? detail.jobId || null : null });
  schedule();
}

function onVisible() {
  if (!document.hidden) check();
}

function subscribe(listener) {
  listeners.add(listener);
  if (listeners.size === 1) {
    window.addEventListener('peakclip:run', onRunEvent);
    window.addEventListener('peakclip:account', onAccountChange);
    document.addEventListener('visibilitychange', onVisible);
    check();
  }
  return () => {
    listeners.delete(listener);
    if (!listeners.size) {
      window.removeEventListener('peakclip:run', onRunEvent);
      window.removeEventListener('peakclip:account', onAccountChange);
      document.removeEventListener('visibilitychange', onVisible);
      clearTimeout(timer);
      timer = null;
    }
  };
}

/* `enabled` — есть ли кого спрашивать: у гостя и у локального инструмента
   без аккаунтов шапке показывать нечего. */
export function useRunActive(enabled = true) {
  const [value, setValue] = useState(state);
  useEffect(() => {
    if (!enabled) return undefined;
    setValue(state);
    return subscribe(setValue);
  }, [enabled]);
  return enabled ? value : { active: false, jobId: null };
}
