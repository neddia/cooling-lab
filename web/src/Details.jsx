import { useState } from "react";
import { PartAlarms } from "./Alarms.jsx";
import DataPath from "./DataPath.jsx";
import { LogicBlock } from "./Logic.jsx";
import PriorityArray from "./PriorityArray.jsx";
import Trend from "./Trend.jsx";
import { clock, quality, show } from "./format.js";
import { PARTS, alarmParts, partOutputs, partPoints } from "./plant.js";

/** The clicked part: its alarms, a trend, its live points, and what it is. */
export default function Details({ picked, live }) {
  const part = PARTS[picked];
  const rows = partPoints(part, live.info);
  const [chosen, setChosen] = useState(part.main);
  const point = rows.find((p) => p.id === chosen) ?? rows[0];
  const outputs = partOutputs(picked, live.info).filter((p) => live.logic?.outputs[p.id]);
  const alarms = live.alarms?.filter((a) => alarmParts(a).includes(picked)) ?? [];

  return (
    <>
      <h2>{part.title}</h2>
      <p className="kind">{part.kind}</p>
      <PartAlarms alarms={alarms} live={live} />
      {point && <h3>{point.description}</h3>}
      {point && <Trend point={point} />}
      {point && point.id in live.arrays && <PriorityArray id={point.id} info={live.info} arrays={live.arrays} siteLink={live.siteLink} />}

      <h3>Live points</h3>
      {rows.length === 0 ? (
        <p className="empty">None yet. {live.info.length ? "This part has no points in the system, so its picture is only a drawing." : "The site server hasn't sent its point list."}</p>
      ) : (
        <ul className="points">
          {rows.map((p) => {
            const q = quality(live, p.id), now = live.points[p.id];
            return (
              <li key={p.id} className={q}>
                <button aria-pressed={p.id === point.id} title="Show its trend" onClick={() => setChosen(p.id)}>
                  <span>{p.description}</span>
                  <b>{show(now, p.units)}</b>
                  <small><code>{p.id}</code> · {p.source}</small>
                  <small className="when">{q === "good" ? "" : `⚠ ${q} · `}{clock(now?.ts)}</small>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {point && <DataPath key={point.id} point={point} live={live} />}
      <h3>What it does</h3>
      <p>{part.does}</p>
      <h3>How it's controlled</h3>
      <p>{part.control}</p>
      {outputs.map((p) => <LogicBlock key={p.id} point={p} live={live} />)}
    </>
  );
}
