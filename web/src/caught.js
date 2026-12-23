/**
 * Lining up faults with what noticed them. Pure functions, on Unix seconds.
 *
 * The alarms and the detector don't know about faults, so nothing says which
 * alarm belongs to which fault. All we can honestly say is what came first after
 * a fault started and before it was cleared.
 */
export function after(fault, events, now) {
  const end = fault.cleared_at ?? now;
  return events
    .filter((e) => e.raised_at >= fault.started_at && e.raised_at <= end)
    .sort((a, b) => a.raised_at - b.raised_at);
}

const AFTERMATH_S = 300; // the plant needs a while to settle once a fault is cleared

/** Was another fault there at the same time, or just before? Then its alarms can
 * land in this one, and the match is uncertain. */
export function overlaps(fault, all, now) {
  const end = fault.cleared_at ?? now;
  return all.some((f) => f.id !== fault.id && f.started_at < end && (f.cleared_at ?? now) + AFTERMATH_S > fault.started_at);
}

export function lasted(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 120) return `${s} s`;
  if (s < 7200) return `${Math.floor(s / 60)} min ${s % 60} s`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

/** "HALL.A" is a zone, "CHWP-1" the pump. Points keep their names. */
export function place(target) {
  return { "HALL.A": "Zone A", "HALL.B": "Zone B", HALL: "Hall sensors", METERS: "Power meters", "CH-1": "Chiller", "CHWP-1": "Pump" }[target] ?? target;
}

export const SETTLES_S = 20 * 60; // after a start the detector took up to 20 minutes to be quiet, see docs/RESULTS.md

/** When the controller started, or null. Its heartbeat goes up by one a second
 * from zero, so it tells. The plant starts with it. */
export function startedAt(live) {
  const beat = live.points["CTRL.HEARTBEAT"];
  return beat?.quality === "good" ? beat.ts - beat.value : null;
}

/** Did this alert come while the plant was still settling after a start? A beat
 * is a little over a second, so the start looks later than it was as hours pass. */
export function fromStartUp(raisedAt, started) {
  if (started === null) return false;
  const drift = (Date.now() / 1000 - started) * 0.05;
  return raisedAt >= started - drift && raisedAt < started + SETTLES_S;
}
