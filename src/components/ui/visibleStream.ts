/**
 * An EventSource kept open only while the page is visible. A browser gives an origin six connections over HTTP/1.1
 * and every open stream holds one, so six tabs of the app left in the background used to leave the seventh waiting
 * for a connection, its stream and its fetches alike. A hidden tab now closes its stream after `graceMs`; showing it
 * again calls `open` for a new one, which the caller points after the last event it has, so nothing is missed or
 * shown twice. `onReopen` runs on each reopening, for a view that reads more than the stream.
 */
export function streamWhileVisible(open: () => EventSource, { graceMs = 10_000, onReopen }: { graceMs?: number; onReopen?: () => void } = {}): () => void {
  let source: EventSource | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let opened = false;
  const start = () => {
    if (source) return;
    source = open();
    if (opened) onReopen?.();
    opened = true;
  };
  const stop = () => {
    source?.close();
    source = null;
  };
  const onVisibility = () => {
    if (document.visibilityState === "hidden") {
      timer ??= setTimeout(() => {
        timer = null;
        stop();
      }, graceMs);
      return;
    }
    if (timer) clearTimeout(timer);
    timer = null;
    start();
  };
  if (document.visibilityState !== "hidden") start();
  document.addEventListener("visibilitychange", onVisibility);
  return () => {
    document.removeEventListener("visibilitychange", onVisibility);
    if (timer) clearTimeout(timer);
    stop();
  };
}
