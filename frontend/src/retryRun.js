// The platforms accepted by JobRequest and offered by the run form.
export function canRetryPlatform(platform) {
  return ['twitch', 'youtube', 'kick'].includes(platform);
}
