/** Use the clip's actual file extension for the browser download name. */
export function exportFilename(title: unknown, url: unknown): string {
  const base = String(title || '').trim() || 'clip'
  const ext = /\.([a-z0-9]{2,4})(?:[?#]|$)/i.exec(String(url || ''))
  return ext ? `${base}.${ext[1]}` : base
}
