import { useEffect, useState } from "react";
import { clock, quality, show } from "./format.js";

/** The newest saved reading. `ts` is null while nothing is known. */
function useSaved(id) {
  const [saved, setSaved] = useState({ ts: null, note: "Checking" });
  useEffect(() => {
    let current = true;
    const load = async () => {
      let next;
      try {
        const start = Date.now() / 1000 - 120;
        const reply = await fetch(`/api/history?${new URLSearchParams({ point: id, start, max_points: 200 })}`);
        if (!reply.ok) throw new Error();
        const row = (await reply.json()).points[id].findLast((r) => r[1] !== null);
        next = row ? { ts: row[0], value: row[1] } : { ts: null, note: "Nothing saved in the last 2 minutes" };
      } catch {
        next = { ts: null, note: "Can't be reached" };
      }
      if (current) setSaved(next);
    };
    load();
    const again = setInterval(load, 3000);
    return () => { current = false; clearInterval(again); };
  }, [id]);
  return saved;
}

/** Follows one number from its sensor to this screen, and marks the first
 * break. Times are the ones each stage reports; none are estimated. */
export default function DataPath({ point, live }) {
  const saved = useSaved(point.id);
  const now = live.points[point.id];
  const q = quality(live, point.id);
  const made = !point.device;

  // The break nearest the screen hides everything behind it
  const cut = !live.siteLink ? "site" : !live.controllerLink ? "controller" : q !== "good" ? "device" : null;

  const stops = [
    !made && {
      id: "device", name: point.device, detail: point.source,
      cut: q === "bad" ? "The device reports a fault, or never answered" : "The controller gets no answer from here",
    },
    {
      id: "controller", name: "Controller", time: now?.ts, cut: "The site server can't read the controller",
      detail: made ? "Worked out here" : `Read it over ${point.protocol === "modbus" ? "Modbus TCP" : "BACnet/IP"}: ${show(now, point.units)}`,
    },
    {
      id: "site", name: "Site server", time: live.sentAt, cut: "The screen can't reach the site server",
      detail: `Read it over OPC UA as ${point.opcua_node}, then sent it here`,
    },
    {
      id: "screen", name: "This screen", time: live.receivedAt || null,
      detail: `Shows ${show(now, point.units)}${q === "good" ? "" : `, marked ${q}`}`,
    },
  ].filter(Boolean);

  return (
    <>
      <h3>How this number got here</h3>
      <ol className="path">
        {stops.map((s) => (
          <li key={s.id} className={cut === s.id ? "broken" : ""}>
            <b>{s.name}</b>
            <time>{s.time ? clock(s.time) : ""}</time>
            <small>{s.detail}</small>
            {cut === s.id && <span className="cut">⚠ {s.cut}</span>}
          </li>
        ))}
      </ol>
      <p className="readout">
        Database, a side branch of the site server: {saved.ts ? `last saved ${show({ value: typeof now?.value === "boolean" ? saved.value >= 0.5 : saved.value }, point.units)} at ${clock(saved.ts)}` : saved.note}.
      </p>
    </>
  );
}
