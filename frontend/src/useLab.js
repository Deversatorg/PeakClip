import { useHealth } from './features/run/useHealth';

// Existing consumers keep their null/boolean contract. The shared health
// store supplies their flags and retries an unconfirmed response.
function useHealthFlag(name) {
  const health = useHealth();
  if (health.status === 'unknown') return null;
  return health.data?.[name] === true;
}

export function useLab() { return useHealthFlag('lab'); }
export function useAuthEnabled() { return useHealthFlag('auth'); }
export function useGoogleAuth() { return useHealthFlag('google'); }
