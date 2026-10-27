/** Последний прогон, за которым следила эта вкладка до перезагрузки. */
export const WATCH_KEY = 'peakclip:watchRun'

export interface RunMark { job: string; owner: string | null }

/** В памяти браузера лежит только отпечаток адреса, без самого адреса. */
export function ownerTag(account: { email?: string | null } | null | undefined): string | null {
  const email = account?.email
  if (!email) return null
  let hash = 5381
  for (const ch of email) hash = ((hash * 33) ^ ch.codePointAt(0)!) >>> 0
  return hash.toString(36)
}

export function rememberRun(storage: Storage, job: string, owner: string | null): void {
  try { storage.setItem(WATCH_KEY, JSON.stringify({ job, owner })) }
  catch { /* закрытое хранилище не мешает прогону */ }
}

export function forgetRun(storage: Storage, job?: string | null): void {
  try {
    const saved = JSON.parse(storage.getItem(WATCH_KEY) || 'null') as Partial<RunMark> | null
    if (!job || !saved || saved.job === job) storage.removeItem(WATCH_KEY)
  } catch { /* нечего забывать */ }
}

export function watchedRun(storage: Storage, owner: string | null): string | null {
  try {
    const saved = JSON.parse(storage.getItem(WATCH_KEY) || 'null') as Partial<RunMark> | null
    if (!saved?.job) return null
    if ((saved.owner || null) !== owner) {
      storage.removeItem(WATCH_KEY)
      return null
    }
    return saved.job
  } catch { return null }
}
