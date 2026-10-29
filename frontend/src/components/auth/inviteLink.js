// Только fragment может содержать приглашение: query браузер уже отправил
// серверу в первом запросе. Старый query-код удаляем, но не используем.
export function readInviteLink(href) {
  const url = new URL(href);
  const fragment = new URLSearchParams(url.hash.slice(1));
  const invite = fragment.get('invite');
  const email = fragment.get('email');
  const legacyQuery = url.searchParams.has('invite') || url.searchParams.has('email');
  if (!invite && !email && !legacyQuery) return null;
  url.searchParams.delete('invite');
  url.searchParams.delete('email');
  fragment.delete('invite');
  fragment.delete('email');
  const hash = fragment.toString();
  return {
    invite,
    email,
    cleanUrl: url.pathname + url.search + (hash ? `#${hash}` : ''),
  };
}
