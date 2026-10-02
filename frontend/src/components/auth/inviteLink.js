// Поддерживаем старые ссылки с query, но новые содержат код во fragment:
// fragment браузер не отправляет серверу. В обоих случаях секрет убирается
// из адресной строки сразу после чтения.
export function readInviteLink(href) {
  const url = new URL(href);
  const fragment = new URLSearchParams(url.hash.slice(1));
  const invite = fragment.get('invite') || url.searchParams.get('invite');
  const email = fragment.get('email') || url.searchParams.get('email');
  if (!invite && !email) return null;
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
