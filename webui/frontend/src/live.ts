const OPTIONS = [0, 15000, 60000] as const;
export type LiveInterval = (typeof OPTIONS)[number];
const STORAGE_KEY = "parser-registry:live-refresh";

function storedInterval(): LiveInterval {
  const stored = Number(window.localStorage.getItem(STORAGE_KEY));
  return (OPTIONS as readonly number[]).includes(stored) ? stored as LiveInterval : 0;
}

let intervalMs: LiveInterval = storedInterval();
const listeners = new Set<() => void>();

export function liveInterval(): LiveInterval {
  return intervalMs;
}

export function setLiveInterval(value: LiveInterval) {
  intervalMs = value;
  window.localStorage.setItem(STORAGE_KEY, String(value));
  listeners.forEach((listener) => listener());
}

export function subscribeLive(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
