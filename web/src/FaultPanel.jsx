import { useState } from "react";
import { lasted, place } from "./caught.js";
import { useFaults } from "./useFaults.js";

const percent = (x) => `${Math.round(x * 100)}%`;
const OVER = [[0, "At once"], [10, "10 min"], [30, "30 min"], [120, "2 h"]]; // simulated time

/** Buttons that break things. They change the plant or a device, never a number on screen. */
export default function FaultPanel() {
  const { faults, problem, start, clear } = useFaults();
  const [open, setOpen] = useState(null);

  return (
    <>
      <h2>Break something</h2>
      <p className="kind">These change the simulated plant or its devices. Nothing tells the controller, the basic alarms or the vector-based alerts, which flag readings that don't look like normal operation.</p>
      {problem && <p className="problem" role="alert">⚠ {problem}</p>}
      {!faults && !problem && <p className="empty">Loading.</p>}
      {faults && (
        <>
          <h3>Broken now</h3>
          {faults.active.length === 0 && <p className="empty">Nothing.</p>}
          {faults.active.map((f) => <Active key={f.id} fault={f} speed={faults.speed} clear={clear} slow={faults.kinds.find((k) => k.kind === f.kind)?.slow} />)}
          {faults.active.length > 1 && <button className="ack" onClick={() => clear()}>Clear all</button>}

          <h3>Faults</h3>
          <ul className="faults">
            {faults.kinds.map((k) => (
              <li key={k.kind}>
                <button aria-expanded={open === k.kind} onClick={() => setOpen(open === k.kind ? null : k.kind)}>{k.name}</button>
                {open === k.kind && <Form kind={k} speed={faults.speed} start={start} />}
              </li>
            ))}
          </ul>
        </>
      )}
    </>
  );
}

function Active({ fault, speed, clear, slow }) {
  const growing = slow && fault.amount < fault.severity;
  return (
    <div className="card fault">
      <div>
        <b>{fault.name}: {place(fault.target)}</b>
        <small>
          {growing ? `${percent(fault.amount)} now, growing to ${percent(fault.severity)}` : `Severity ${percent(fault.severity)}`}
          {" · "}for {lasted(Date.now() / 1000 - fault.started_at)}{speed !== 1 && ` at ${speed}x speed`}
        </small>
        <button className="ack" onClick={() => clear(fault.id)}>Clear</button>
      </div>
    </div>
  );
}

function Form({ kind, speed, start }) {
  const [target, setTarget] = useState(kind.targets[0]);
  const [severity, setSeverity] = useState(1);
  const [over, setOver] = useState(10);
  const [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true);
    await start({ kind: kind.kind, target, severity, ...(kind.slow && { over_min: over }) });
    setBusy(false);
  };
  return (
    <div className="form">
      <p>{kind.description}</p>
      <label>Where
        <select value={target} onChange={(e) => setTarget(e.target.value)}>
          {kind.targets.map((t) => <option key={t} value={t}>{place(t)}</option>)}
        </select>
      </label>
      <label>Severity: {percent(severity)}
        <input type="range" min="0.1" max="1" step="0.1" value={severity} onChange={(e) => setSeverity(Number(e.target.value))} />
      </label>
      <small>{kind.severity_means}</small>
      {kind.slow && (
        <label>Grows over
          <select value={over} onChange={(e) => setOver(Number(e.target.value))}>
            {OVER.map(([min, name]) => <option key={min} value={min}>{name}</option>)}
          </select>
          {speed !== 1 && over > 0 && <small>{lasted((over * 60) / speed)} of real time at {speed}x speed</small>}
        </label>
      )}
      <button className="break" disabled={busy} onClick={go}>Break it</button>
    </div>
  );
}
