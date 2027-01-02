// The satellite images of the radar page are loaded as they are needed: the shown one and its
// neighbours at once, the rest of the window (nearest first) only once the visitor plays or
// moves the slider. An image is put on the map only when it is loaded.

/**
 * `stamps` split around the frame nearest to `atMs`: `near` (that frame and up to three next to
 * it) and `rest` (the others, nearest first, later before earlier).
 * @param {string[]} stamps
 * @param {number} atMs
 * @param {(stamp: string) => number | null} parse
 */
export function satelliteOrder(stamps, atMs, parse) {
  const frames = stamps.map((stamp) => ({ stamp, ms: parse(stamp) })).filter((f) => f.ms != null).sort((a, b) => a.ms - b.ms);
  if (!frames.length) return { near: [], rest: [] };
  let at = 0;
  frames.forEach((f, i) => {
    if (Math.abs(f.ms - atMs) < Math.abs(frames[at].ms - atMs)) at = i;
  });
  // three neighbours, also at an end of the window
  const near = [0, 1, -1, 2, -2, -3, 3].map((d) => at + d).filter((i) => i >= 0 && i < frames.length).slice(0, 4);
  const centre = frames[at].ms;
  const rest = frames
    .filter((_, i) => !near.includes(i))
    .sort((a, b) => Math.abs(a.ms - centre) - Math.abs(b.ms - centre) || b.ms - a.ms);
  return { near: near.map((i) => frames[i].stamp), rest: rest.map((f) => f.stamp) };
}

/**
 * Loads images by URL, each once. `want` starts one at once; `queue` replaces the list of those
 * loaded in the background, at most `parallel` at a time, in its order.
 * @param {{load: (url: string) => Promise<boolean>, onDone?: (url: string, ok: boolean) => void, parallel?: number}} options
 */
export function frameLoader({ load, onDone = () => {}, parallel = 3 }) {
  const state = new Map(); // url → "loading" | "ready" | "failed"
  let waiting = [];
  let loading = 0;
  function start(url) {
    if (state.has(url)) return;
    state.set(url, "loading");
    loading += 1;
    load(url).then((ok) => {
      loading -= 1;
      state.set(url, ok ? "ready" : "failed");
      pump();
      onDone(url, ok);
    });
  }
  function pump() {
    while (loading < parallel && waiting.length) start(waiting.shift());
  }
  return {
    want: start,
    queue(urls) {
      waiting = urls.filter((url) => !state.has(url));
      pump();
    },
    ready: (url) => state.get(url) === "ready",
    failed: (url) => state.get(url) === "failed",
    /** Forget the failures: a fresh frame list may bring them back. */
    retry() {
      for (const [url, s] of state) if (s === "failed") state.delete(url);
    },
  };
}
