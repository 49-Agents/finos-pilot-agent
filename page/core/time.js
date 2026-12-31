// For waits on the page itself. A queued timer that gets its turn after a long task counts
// as one look. Network retries and server deadlines keep their own wall clocks.
export function afterLooks(ms, done) {
  let timer;
  const look = () => {
    if (ms <= 0) return done();
    const next = Math.min(ms, 100);
    ms -= next;
    timer = setTimeout(look, next);
  };
  look();
  return () => clearTimeout(timer);
}
