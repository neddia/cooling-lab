import { useEffect, useState } from "react";
import { clock, show } from "./format.js";

const RANGES = [["10 min", 600], ["1 hour", 3600], ["24 hours", 86_400]];
// Never zoom in closer than this, or sensor noise looks like trouble
const MIN_SPAN = { "°F": 4, "%": 10, kW: 2, GPM: 10, inH2O: 0.1, ms: 10 };
const W = 290, H = 130, LEFT = 40, RIGHT = 6, TOP = 8, BOTTOM = 20;

function useHistory(id, seconds) {
  const [state, setState] = useState({ data: null, problem: null });
  useEffect(() => {
    let current = true;
    const load = async () => {
      const end = Date.now() / 1000;
      const query = new URLSearchParams({ point: id, start: end - seconds, end, max_points: 250 });
      try {
        const reply = await fetch(`/api/history?${query}`);
        if (!reply.ok) throw new Error(reply.status === 503 ? "The database can't be reached, so there is no trend." : "The trend could not be loaded.");
        const data = await reply.json();
        if (current) setState({ data, problem: null });
      } catch (err) {
        if (current) setState({ data: null, problem: err instanceof TypeError ? "The site server isn't answering." : err.message });
      }
    };
    setState({ data: null, problem: null });
    load();
    const again = setInterval(load, seconds > 3600 ? 60_000 : 5000);
    return () => { current = false; clearInterval(again); };
  }, [id, seconds]);
  return state;
}

/** Split at the null rows, so a gap in the data is a gap in the line. */
function pieces(rows) {
  const out = [[]];
  for (const row of rows) row[1] === null ? out.push([]) : out.at(-1).push(row);
  return out.filter((p) => p.length);
}

function ticks(low, high) {
  const raw = (high - low) / 3, size = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((n) => n * size).find((s) => s >= raw);
  const out = [];
  for (let t = Math.ceil(low / step) * step; t <= high + step * 1e-6; t += step) out.push(t);
  return { step, out };
}

export default function Trend({ point }) {
  const [seconds, setSeconds] = useState(600);
  const [hover, setHover] = useState(null);
  const { data, problem } = useHistory(point.id, seconds);
  const rows = data?.points[point.id] ?? [];
  const real = rows.filter((r) => r[1] !== null);

  return (
    <div className="trend">
      <div className="ranges">
        {RANGES.map(([name, s]) => (
          <button key={s} aria-pressed={s === seconds} onClick={() => { setSeconds(s); setHover(null); }}>{name}</button>
        ))}
      </div>
      {problem ? <p className="empty">{problem}</p>
        : !data ? <p className="empty">Loading.</p>
        : real.length === 0 ? <p className="empty">Nothing recorded in this period.</p>
        : <Chart {...{ data, rows, real, point, hover, setHover }} />}
    </div>
  );
}

function Chart({ data, rows, real, point, hover, setHover }) {
  const onOff = !point.units && real.every((r) => r[2] >= 0 && r[3] <= 1);
  let low = Math.min(...real.map((r) => r[2])), high = Math.max(...real.map((r) => r[3]));
  const spare = Math.max(((MIN_SPAN[point.units] ?? 1) - (high - low)) / 2, (high - low) * 0.05);
  [low, high] = onOff ? [-0.1, 1.1] : [low - spare, high + spare];

  const x = (ts) => LEFT + ((ts - data.start) / (data.end - data.start)) * (W - LEFT - RIGHT);
  const y = (v) => TOP + ((high - v) / (high - low)) * (H - TOP - BOTTOM);
  const { step, out } = onOff ? { step: 1, out: [0, 1] } : ticks(low, high);
  const digits = Math.max(0, -Math.floor(Math.log10(step) + 1e-9));

  const line = (piece) => "M" + piece.map((r, i) =>
    (onOff && i ? `H${x(r[0])} V${y(r[1])}` : `${i ? "L" : ""}${x(r[0])} ${y(r[1])}`)).join(" ");
  const band = (piece) => "M" + [...piece.map((r) => `${x(r[0])} ${y(r[3])}`), ...piece.toReversed().map((r) => `${x(r[0])} ${y(r[2])}`)].join(" L") + " Z";

  const move = (e) => {
    const box = e.currentTarget.getBoundingClientRect();
    const ts = data.start + (((e.clientX - box.left) / box.width * W - LEFT) / (W - LEFT - RIGHT)) * (data.end - data.start);
    setHover(rows.reduce((best, r) => (Math.abs(r[0] - ts) < Math.abs(best[0] - ts) ? r : best)));
  };
  const at = hover && hover[0] >= data.start ? hover : null;
  const say = (v) => show({ value: onOff ? v >= 0.5 : v }, point.units);
  const latest = real.at(-1);

  return (
    <>
      <p className="readout">
        {!at ? `Lowest ${say(Math.min(...real.map((r) => r[2])))}, highest ${say(Math.max(...real.map((r) => r[3])))}`
          : at[1] === null ? `${clock(at[0])}: no data` : `${clock(at[0])}: ${say(at[1])}`}
      </p>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" onPointerMove={move} onPointerLeave={() => setHover(null)}
        aria-label={`Trend of ${point.description}. Latest ${say(latest[1])}.`}>
        {out.map((t) => (
          <g key={t}>
            <line x1={LEFT} x2={W - RIGHT} y1={y(t)} y2={y(t)} className="grid" />
            <text x={LEFT - 5} y={y(t) + 4} textAnchor="end">{onOff ? (t ? "On" : "Off") : t.toFixed(digits)}</text>
          </g>
        ))}
        <text x={LEFT} y={H - 4}>{clock(data.start).slice(0, 5)}</text>
        <text x={W - RIGHT} y={H - 4} textAnchor="end">{clock(data.end).slice(0, 5)}</text>
        {pieces(rows).map((p) => (
          <g key={p[0][0]}>
            {!onOff && <path d={band(p)} className="spread" />}
            {p.length > 1 ? <path d={line(p)} className="line" /> : <circle cx={x(p[0][0])} cy={y(p[0][1])} r="1.5" />}
          </g>
        ))}
        {at && <line x1={x(at[0])} x2={x(at[0])} y1={TOP} y2={H - BOTTOM} className="cursor" />}
        {at && at[1] !== null && <circle cx={x(at[0])} cy={y(at[1])} r="4" className="spot" />}
      </svg>
    </>
  );
}
