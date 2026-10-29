/* Shared account bootstrap state. Kept separate from React so its request and
   session races can be exercised without mounting UI components. */
export function createAccountLoader(fetcher, onAccount = () => {}) {
  let firstLoad = null;
  let loaded = false;
  let cached = null;
  let revision = 0;
  let latestRequest = 0;

  function publish(account) {
    revision += 1;
    cached = account;
    loaded = true;
    onAccount(account);
  }

  function loadAccount() {
    if (loaded) return Promise.resolve(cached);
    if (!firstLoad) {
      const requestRevision = revision;
      const requestId = ++latestRequest;
      const request = (async () => {
        let account = null;
        let definitive = false;
        try {
          const response = await fetcher('/api/auth/me');
          if (response.ok) {
            account = await response.json();
            definitive = true;
          } else if (response.status === 401 || response.status === 404) {
            // 401 is a confirmed guest in service mode; 404 is the local
            // account-disabled mode. Other failures may clear transiently.
            definitive = true;
          }
        } catch {
          // Leave the loader unresolved so the next read or online event retries.
        }
        if (definitive && requestRevision === revision && requestId === latestRequest) {
          cached = account;
          loaded = true;
        }
        return cached;
      })();
      firstLoad = request;
      request.finally(() => {
        if (firstLoad === request) firstLoad = null;
      });
    }
    return firstLoad.then(() => cached);
  }

  async function refreshAccount() {
    const requestRevision = revision;
    const requestId = ++latestRequest;
    try {
      const response = await fetcher('/api/auth/me');
      const account = response.ok ? await response.json() : null;
      if (requestRevision !== revision || requestId !== latestRequest) return cached;
      if (response.ok) publish(account);
      else if (response.status === 401 || response.status === 404) publish(null);
    } catch {
      // Keep the last known state when refresh fails.
    }
    return cached;
  }

  return { loadAccount, refreshAccount, publish,
    isLoaded: () => loaded, getAccount: () => cached };
}

/* Retry an unresolved session check with capped exponential backoff. The
   returned controller lets focus/online events retry immediately and lets
   component cleanup stop the timer. */
export function retryAccountUntilResolved(loader, {
  initialDelayMs = 1000,
  maxDelayMs = 30000,
  setTimer = setTimeout,
  clearTimer = clearTimeout,
} = {}) {
  let stopped = false;
  let timer = null;
  let delay = initialDelayMs;
  let inFlight = null;

  const stop = () => {
    stopped = true;
    if (timer !== null) clearTimer(timer);
    timer = null;
  };
  const schedule = () => {
    if (stopped || loader.isLoaded() || timer !== null) return;
    timer = setTimer(attempt, delay);
  };
  const attempt = async () => {
    timer = null;
    if (stopped || loader.isLoaded()) { stop(); return; }
    if (inFlight) return inFlight;
    inFlight = loader.refreshAccount();
    try {
      await inFlight;
    } finally {
      inFlight = null;
    }
    if (loader.isLoaded()) { stop(); return; }
    delay = Math.min(delay * 2, maxDelayMs);
    schedule();
  };

  schedule();
  return {
    retryNow() {
      if (stopped || loader.isLoaded()) { stop(); return Promise.resolve(); }
      if (timer !== null) clearTimer(timer);
      timer = null;
      return attempt();
    },
    cancel: stop,
  };
}
