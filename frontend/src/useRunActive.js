import { useRunStore } from './features/run/useRunStore';

/* Навигация и аккаунт читают общее состояние задания. При открытой форме
   его обновляет один опрос GET /api/jobs/{id}; на остальных страницах стор
   ищет активное задание при подписке, возвращении и раз в 10 секунд. */
export function useRunActive(enabled = true) {
  const run = useRunStore(enabled);
  return { active: run.active, jobId: run.jobId, status: run.status, percent: run.percent };
}
