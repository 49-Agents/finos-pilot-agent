// Install with page.addInitScript. A resource can finish while the app's bundle keeps our
// script from running. Subtract only their scripts in long frames, clipped to the interval.
export function watchBusyTime() {
  if (window.oaElapsed) return;
  const busy = [];
  const collect = (entries) => {
    for (const { startTime, duration, sourceURL } of entries.flatMap(({ scripts }) => scripts)) {
      if (!sourceURL.includes("/our-agent/")) busy.push([startTime, startTime + duration]);
    }
  };
  const frames = new PerformanceObserver((list) => collect(list.getEntries()));
  frames.observe({ type: "long-animation-frame", buffered: true });
  window.oaElapsed = (since, until = performance.now()) => {
    collect(frames.takeRecords());
    const held = busy.reduce((sum, [from, to]) => sum + Math.max(0, Math.min(to, until) - Math.max(from, since)), 0);
    return { ms: until - since - held, busy: held };
  };
  window.oaSinceHello = (first, last) => {
    const hello = performance.getEntriesByType("resource")
      .find(({ name, responseEnd }) => /\/relay\?.*screen/.test(name) && responseEnd > 0);
    return hello && window.oaElapsed(Math.max(first, hello.responseEnd), last);
  };
}
