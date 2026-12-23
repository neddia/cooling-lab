/** Blue (cold) to red (hot). Used for air and water temperature only. */
const COLD = 55, HOT = 100;
const STOPS = [[0, [38, 104, 196]], [0.5, [172, 168, 180]], [1, [200, 60, 48]]];

export function tempColor(point) {
  if (!point || point.value === null || point.quality !== "good") return "var(--unknown)";
  const t = Math.max(0, Math.min(1, (point.value - COLD) / (HOT - COLD)));
  const i = t < STOPS[1][0] ? 0 : 1;
  const [a, from] = STOPS[i], [b, to] = STOPS[i + 1];
  const mix = from.map((c, k) => Math.round(c + ((to[k] - c) * (t - a)) / (b - a)));
  return `rgb(${mix.join(",")})`;
}

/** "good", "stale", "bad", or "none" when the system has no such point yet. */
export function quality(live, id) {
  if (!live.info.some((p) => p.id === id)) return "none";
  return live.points[id]?.quality ?? "bad";
}

/** The value, or null unless it can be trusted right now. */
export function good(live, id) {
  return quality(live, id) === "good" ? live.points[id].value : null;
}

export function show(point, units) {
  if (!point || point.value === null) return "—";
  if (typeof point.value === "boolean") return point.value ? "On" : "Off";
  const { number, unit } = split(point, units);
  return number + (unit === "%" || unit === "°F" || !unit ? unit : " " + unit);
}

/** The number and its unit apart, so the picture can print the unit smaller. */
export function split(point, units) {
  if (!point || point.value === null) return { number: "—", unit: "" };
  const digits = units === "inH2O" ? 2 : units ? 1 : 0;
  const number = point.value.toFixed(digits).replace(/^-(0(\.0+)?)$/, "$1"); // never "-0.0"
  return { number, unit: units ?? "" };
}

const SEVERAL_HOURS = 6 * 3600;
/** A time of day, with the date when it isn't recent. */
export function when(ts) {
  if (Date.now() / 1000 - ts < SEVERAL_HOURS) return clock(ts);
  return new Date(ts * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
}

export function clock(ts) {
  return ts ? new Date(ts * 1000).toLocaleTimeString([], { hour12: false }) : "never";
}
