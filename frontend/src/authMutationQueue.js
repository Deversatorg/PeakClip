/* Login, signup, logout and account deletion all change the browser's shared
   session cookie. The local queue orders forms in one tab; Web Locks extends
   that order across same-origin tabs through the whole response/adoption. */
export function createAuthMutationQueue(lockManager = null) {
  let tail = Promise.resolve();
  let latest = 0;

  return {
    run(operation) {
      const revision = ++latest;
      const withBrowserLock = () => lockManager?.request
        ? lockManager.request('peakclip-session-mutation', operation)
        : operation();
      const result = tail.then(withBrowserLock, withBrowserLock);
      tail = result.then(() => undefined, () => undefined);
      return result.then((outcome) => ({ ...outcome, stale: revision !== latest }));
    },
  };
}
