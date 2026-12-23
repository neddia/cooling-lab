import { quality, show } from "./format.js";
import { PARTS, partOutputs } from "./plant.js";

const MODES = {
  loop: "Loop in control",
  override: "Overridden",
  hold: "Holding",
  safety: "Safety action",
  interlocks: "On/off checks",
  fixed: "Fixed setting",
  optimizer: "Optimizer",
};

const signed = (v, units) => (v >= 0 ? "+" : "") + show({ value: v }, units);

/** The decision in one sentence, built only from the numbers on show. */
function sentence(it, units, inUnits) {
  const { mode, why, loop, value } = it;
  if (mode === "safety") return `${why[0].toUpperCase()}${why.slice(1)}.`;
  if (mode === "hold") return "The CRAH has stopped. Its last fan command is held, so it can start again, and the loop is frozen.";
  if (mode === "override") return "Someone stronger than normal control is driving this. The loop follows along, so nothing jumps on release.";
  if (mode === "fixed") return "A constant setting. No loop changes it.";
  if (mode === "optimizer") return "The optimizer is choosing this setpoint to save power.";
  if (mode === "interlocks") return `The controller wants it ${value ? "on" : "off"}.`;
  const off = loop.measurement - loop.setpoint;
  const near = Math.abs(off) < 0.05 ? "The reading is at its setpoint." : `The reading is ${show({ value: Math.abs(off) }, inUnits)} ${off >= 0 ? "above" : "below"} its setpoint.`;
  const total = loop.p + loop.i;
  if (total > loop.high) return `${near} The loop wants more than its limit, so it is held at ${show({ value: loop.high }, units)}.`;
  if (total < loop.low) return `${near} The loop wants less than its limit, so it is held at ${show({ value: loop.low }, units)}.`;
  return `${near} P reacts to that now. I has built up over time.`;
}

/** Why one command is what it is: reading, loop, limits, command. */
export function LogicBlock({ point, live }) {
  const it = live.logic?.outputs[point.id];
  if (!it) return null;
  const { loop, mode } = it;
  const trusted = live.siteLink && live.logic.quality === "good";
  const units = point.units;
  const inUnits = loop && live.info.find((p) => p.id === loop.inputs[0])?.units;
  const used = mode === "loop" || mode === "override";
  const idle = used ? "" : "idle";
  const array = live.arrays[point.id];
  const winner = array?.levels ? array.levels.findIndex((v) => v !== null) + 1 : 0;
  const now = live.points[point.id];

  return (
    <section className={`logic ${trusted ? "" : "untrusted-block"}`} aria-label={`Logic of ${point.id}`}>
      <header>
        <b>{point.description}</b>
        <span className={`mode ${mode === "override" || mode === "safety" || mode === "hold" || mode === "optimizer" ? "special" : ""}`}>{MODES[mode] ?? mode}</span>
      </header>
      {!trusted && <b className="untrusted">⚠ Not live. These are the last known numbers.</b>}
      <p className="says">{sentence(it, units, inUnits)}</p>

      <div className="chain">
        {loop && (
          <div className={`readings ${idle}`}>
            <h4>{loop.inputs.length > 1 ? "Readings, highest is used" : "Reading"}</h4>
            <dl>
              {loop.inputs.map((id) => (
                <Row key={id} name={id} value={show(live.points[id], inUnits) + (quality(live, id) === "good" ? "" : " ⚠")} />
              ))}
            </dl>
          </div>
        )}
        {loop && (
          <div className={idle}>
            <h4>PI loop{used ? "" : ", last numbers used"}</h4>
            <dl>
              <Row name="Setpoint" value={show({ value: loop.setpoint }, inUnits)} />
              <Row name="Error" value={signed(loop.measurement - loop.setpoint, inUnits)} />
              <Row name="P" value={signed(loop.p, units)} />
              <Row name="I" value={signed(loop.i, units)} />
            </dl>
          </div>
        )}
        <div>
          <h4>Controller asks for</h4>
          <span className="big">{show({ value: it.value }, units)}</span>
          {loop && <small>kept between {loop.low} and {loop.high}{units}</small>}
        </div>
        <div>
          <h4>Command at the device</h4>
          <span className="big">{show(now, units)}{quality(live, point.id) === "good" ? "" : " ⚠"}</span>
          <small>{winner ? `priority level ${winner} is in control` : array?.levels ? "all 16 levels are empty" : "priority levels not read"}</small>
        </div>
      </div>

      {it.conditions.length > 0 && (
        <ul className="checks">
          {it.conditions.map((c) => (
            <li key={c.name} className={c.ok ? "" : "no"}>
              {c.ok ? `✓ ${c.name}` : c.wait_s > 0 ? `◷ Not yet: ${c.name} (${c.wait_s} s left)` : `✗ Not true: ${c.name}`}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Row({ name, value }) {
  return <><dt>{name}</dt><dd>{value}</dd></>;
}

/** Everything the controller drives, in the order it works things out. */
export function LogicView({ live }) {
  if (!live.logic || Object.keys(live.logic.outputs).length === 0) {
    return <div className="scroll pad"><p className="empty">The controller hasn't sent its logic.</p></div>;
  }
  return (
    <div className="scroll pad">
      {["CRAH-1", "CRAH-2", "CHWP-1", "CH-1"].map((id) => (
        <section key={id}>
          <h2>{PARTS[id].title}</h2>
          <div className="pair">
            {partOutputs(id, live.info).map((p) => <LogicBlock key={p.id} point={p} live={live} />)}
          </div>
        </section>
      ))}
    </div>
  );
}
