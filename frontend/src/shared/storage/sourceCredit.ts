export const SOURCE_CREDIT_KEY = 'peakclip_source_credit'

export function readSourceCredit(): boolean {
  try { return localStorage.getItem(SOURCE_CREDIT_KEY) === '1' } catch { return false }
}

export function writeSourceCredit(enabled: boolean): void {
  try { localStorage.setItem(SOURCE_CREDIT_KEY, enabled ? '1' : '0') } catch { /* private mode */ }
}
