import { useState } from "react";
import { clock } from "./format.js";

/** Who writes where in this plant. See docs/CONTRACTS.md. */
const USED_BY = { 5: "Safety action (controller)", 8: "Operator override", 14: "Normal control (controller)" };

function text(value, point) {
  if (value === null) return "—";
  if (point.bacnet_object.startsWith("binary")) return value ? "On" : "Off";
  return value.toFixed(1) + (point.units ?? "");
}

/**
 * All 16 levels of one command. The strongest level that isn't empty wins.
 * Needs only `info`, `arrays` and `siteLink` from useLive().
 * Pass `id` to fix it on one command. Without it, there is a list to pick from.
 */
export default function PriorityArray({ info, arrays, siteLink, id }) {
  const outputs = info.filter((p) => p.id in arrays);
  const [picked, setPicked] = useState("CRAH-1.SF_CMD");
  const point = outputs.find((p) => p.id === (id ?? picked));
  if (!point) return null;

  const { levels, quality: sent, ts } = arrays[point.id];
  const quality = !siteLink && sent === "good" ? "stale" : sent;
  const winner = levels ? levels.findIndex((v) => v !== null) : -1;

  return (
    <section className={`priorities ${quality}`} aria-label={`Priority array of ${point.id}`}>
      <h3>Who is in control of{" "}
        {id ? <code>{id}</code> : (
          <select value={picked} onChange={(e) => setPicked(e.target.value)} aria-label="Command">
            {outputs.map((p) => <option key={p.id}>{p.id}</option>)}
          </select>
        )}
      </h3>
      <p>
        {quality !== "good" && <b className="untrusted">⚠ {quality.toUpperCase()} </b>}
        {point.description}. The lowest level that isn't empty wins. Read at {clock(ts)}.
      </p>
      {!levels ? <p>No priority array has been read.</p> : (
        <ol>
          {levels.map((value, i) => (
            <li key={i} className={i === winner ? "winner" : value === null ? "empty" : "waiting"}>
              <span>{i + 1}</span>
              <b>{text(value, point)}</b>
              <small>{USED_BY[i + 1]}{i === winner ? " ◀ in control" : value !== null ? " (waiting)" : ""}</small>
            </li>
          ))}
          <li className={winner < 0 ? "winner" : "waiting"}>
            <span>default</span>
            <b>{text(typeof point.default === "boolean" ? Number(point.default) : point.default, point)}</b>
            <small>Used when all 16 are empty{winner < 0 ? " ◀ in control" : ""}</small>
          </li>
        </ol>
      )}
    </section>
  );
}
