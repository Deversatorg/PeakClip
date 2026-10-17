/* Login, signup, logout and account deletion all change the browser's session
   cookie. Serialize them so an older response cannot set its cookie after a
   newer account has already been adopted in this tab. */
export function createAuthMutationQueue() {
  let tail = Promise.resolve();
  let latest = 0;

  return {
    run(operation) {
      const revision = ++latest;
      const result = tail.then(operation, operation);
      tail = result.then(() => undefined, () => undefined);
      return result.then((outcome) => ({ ...outcome, stale: revision !== latest }));
    },
  };
}
