/* Render requests can outlive the session that opened the clip editor. Keep
   their 401 handling aligned with the other authenticated UI actions. */
export function handleRenderSessionExpiry(error, { askToSignIn, refreshAccount }) {
  if (error?.status !== 401) return false;

  askToSignIn();
  void Promise.resolve().then(() => refreshAccount()).catch(() => {});
  return true;
}
