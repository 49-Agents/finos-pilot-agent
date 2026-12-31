// What we keep in the browser. Every key starts with "oa.". A closed or full storage is no error:
// the page then works without memory.

const PREFIX = "oa.";

const over = (storage) => ({
  get(key, fallback = null) {
    try { return JSON.parse(storage().getItem(PREFIX + key)) ?? fallback; } catch { return fallback; }
  },
  set(key, value) {
    try {
      if (value === null || value === undefined) storage().removeItem(PREFIX + key);
      else storage().setItem(PREFIX + key, JSON.stringify(value));
    } catch { /* closed or full */ }
  },
});

/** Stays in this browser. */
export const memory = over(() => window.localStorage);
/** Stays in this tab, through reloads. */
export const tabMemory = over(() => window.sessionStorage);
