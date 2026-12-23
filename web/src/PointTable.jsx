import { Icon } from "./Alarms.jsx";
import { clock, quality, show } from "./format.js";

/** The alarms that are about this reading and still active. */
const about = (id, alarms) => alarms?.filter((a) => a.state !== "cleared" && (a.point ? a.point === id : id.startsWith(`${a.equipment}.`))) ?? [];

/** Every point in the system, whether or not the picture shows it. */
export default function PointTable({ live }) {
  return (
    <div className="scroll points-tab">
      <p>
        <b>Data quality is about the number, not the machine.</b> "Good" means it is fresh and arrived properly: a stopped fan reads 0%, and that is good data.
        "Stale" or "bad" means don't trust the number. Whether the equipment is in trouble is in the Alarm column.
        A frozen or drifting sensor still says "good", because it keeps sending numbers.
      </p>
      <table>
        <thead>
          <tr><th>Point</th><th>Description</th><th className="num">Value</th><th>Data quality</th><th>Alarm</th><th className="num">Measured</th><th>Source</th></tr>
        </thead>
        <tbody>
          {live.info.map((p) => {
            const q = quality(live, p.id), now = live.points[p.id];
            return (
              <tr key={p.id} className={q}>
                <td><code>{p.id}</code></td>
                <td>{p.description}</td>
                <td className="num">{show(now, p.units)}</td>
                <td>{q === "good" ? "good" : `⚠ ${q}`}</td>
                <td>{about(p.id, live.alarms).map((a) => <div key={a.id}><Icon alarm={a} /> {a.description}</div>)}</td>
                <td className="num">{clock(now?.ts)}</td>
                <td>{p.source}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
