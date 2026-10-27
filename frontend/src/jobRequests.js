/* Запуск прогона живёт в shared/api/jobs, попытка — в shared/storage/jobAttempt.
   Файл оставлен под прежним именем: тест production (test_job_request_retry.cjs,
   P02) грузит submitJob и clearJobAttempt отсюда. Убирается после слияния с
   production вместе со старой формой. jobError и recoverJobRequest не
   переносились: их никто не вызывал. */
export { submitJob } from './shared/api/jobs'
export { clearJobAttempt } from './shared/storage/jobAttempt'
