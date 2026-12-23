import { useEffect, useState } from "react";
import { after, fromStartUp, lasted, overlaps, place, SETTLES_S, startedAt } from "./caught.js";
import { show, when } from "./format.js";
import { useFaults } from "./useFaults.js";

/** What the site recorded since `start`: alarms, or detector alerts. */
function useRecorded(url, start, on) {
  const [state, setState] = useState({ rows: [], problem: null });
  useEffect(() => {
    if (!on || !start) return;
    let current = true;
    const load = async () => {
      try {
        // Only the time range is sent. The site server must not learn about the fault.
        const reply = await fetch(`${url}?${new URLSearchParams({ start: Math.floor(start / 3600) * 3600, limit: 1000 })}`);
        if (!reply.ok) throw new Error();
        const rows = await reply.json();
        if (current) setState({ rows, problem: null });
      } catch {
        if (current) setState({ rows: [], problem: "History can't be reached" });
      }
    };
    load();
    const again = setInterval(load, 2000);
    return () => { current = false; clearInterval(again); };
  }, [url, start, on]);
  return state;
}

const STATES = {
  starting: "Starting up", normal: "The readings look normal", unusual: "The readings look unusual, but not for long enough to raise an alert",
  alert: "An alert is on", blind: "Can't tell, because data is missing",
};

const KINDS = { critical: "Critical alarm", warning: "Warning alarm", detector: "Vector-based alert" };
const SHAPES = { critical: "M0 -7 L7 0 L0 7 L-7 0 Z", warning: "M0 -7 L7 6 L-7 6 Z", detector: "M-6 0 a6 6 0 1 0 12 0 a6 6 0 1 0 -12 0 Z" };

/** One shape for each kind, so it doesn't depend on color. */
function Mark({ kind }) {
  return <svg className={`mark ${kind}`} viewBox="-8 -8 16 16" aria-hidden="true"><path d={SHAPES[kind]} /></svg>;
}

/** The stored pattern an alert is most like. A guess, never knowledge of the fault. */
const guess = (a) => {
  const best = a.looks_like[0];
  return best ? `${best.name}${best.target ? `, ${place(best.target)}` : ""}` : null;
};

/** What was going on when the alert came, so its guess isn't read as an answer to a later fault. */
function Why({ alert, faults, started }) {
  if (fromStartUp(alert.raised_at, started)) {
    return (
      <p className="notice">
        <b>This is most likely the start-up, not a fault.</b> The plant started at {when(started)}, and until it settles its readings don't look like normal operation.
        The readings and the guess below are from {when(alert.raised_at)}. They say nothing about a fault that began later.
      </p>
    );
  }
  if (!faults) return null;
  const there = faults.filter((f) => f.started_at <= alert.raised_at && (f.cleared_at ?? Infinity) >= alert.raised_at);
  if (there.some((f) => !f.cleared_at)) return null;
  if (there.length) return <p className="notice">The fault is cleared. The alert goes once the plant looks normal again, which can take about 25 minutes.</p>;
  return <p className="notice">Nothing was broken when this alert came. The plant may still have been settling after an earlier fault or a change.</p>;
}

/** Which readings made the detector alert, and what it would have expected. */
function AlertCard({ alert, live, faults, started }) {
  const about = (id) => live.info.find((p) => p.id === id);
  return (
    <div className="card fault">
      <div>
        <b>Alert since {when(alert.raised_at)}</b>
        <Why alert={alert} faults={faults} started={started} />
        <table>
          <thead><tr><th>Reading</th><th className="num">At the alert</th><th className="num">Normal for these conditions</th><th className="num">Share of the difference</th></tr></thead>
          <tbody>
            {alert.readings.map((r) => (
              <tr key={r.point}>
                <td>{about(r.point)?.description ?? ""} <code>{r.point}</code></td>
                <td className="num">{show(r, about(r.point)?.units)}</td>
                <td className="num">{show({ value: r.normal }, about(r.point)?.units)}</td>
                <td className="num">{Math.round(r.share * 100)}%</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p>{guess(alert)
          ? <>Best guess, from the stored fault pattern it is most like: <b>{alert.looks_like.map((g) => `${g.name}, ${place(g.target ?? "")} (${Math.round(g.similarity * 100)}% alike)`).join("; ")}</b>. Nothing told it what was broken.</>
          : "It is not like any stored fault pattern."}</p>
      </div>
    </div>
  );
}

export default function Timeline({ live, onBreak }) {
  const { faults, problem } = useFaults();
  const { detector } = live;
  const now = Date.now() / 1000;
  const all = faults ? [...faults.active, ...faults.past].sort((a, b) => b.started_at - a.started_at) : [];
  const oldest = all.at(-1)?.started_at;
  const alarms = useRecorded("/api/alarms/history", oldest, true);
  const alerts = useRecorded("/api/detector/history", oldest, Boolean(detector));
  const started = startedAt(live);
  const settling = started !== null && now - started < SETTLES_S;

  return (
    <div className="scroll pad timeline">
      <h2>What notices a fault first: basic alarms or vector-based alerts?</h2>
      <p>
        <b>Try it:</b> <button className="ack" onClick={onBreak}>Break something</button> then come back here.
        Each fault gets two bars that start when it began. A mark shows when something noticed it.
      </p>
      <p className="quiet">
        <b>Basic alarms</b> follow fixed rules, such as a temperature above its limit. <b>Vector-based alerts</b> flag readings that don't look like normal operation:
        each minute's readings become a list of numbers, a vector, which is compared with thousands of normal minutes. They need five odd minutes in a row, so they are slower,
        but they can catch faults that set off no basic alarm. Neither is told what was broken.
      </p>
      <ul className="key" aria-label="Key">{Object.keys(KINDS).map((k) => <li key={k}><Mark kind={k} /> {KINDS[k]}</li>)}</ul>
      {problem && <p className="problem" role="alert">⚠ {problem}</p>}
      {!faults && !problem && <p className="empty">Loading.</p>}
      {faults && all.length === 0 && <p className="empty">Nothing has been broken since the plant started.</p>}
      <div className="lines">
        {all.map((f) => (
          <Line key={f.id} fault={f} now={now} mixed={overlaps(f, all, now)}
            alarms={alarms.problem ? null : after(f, alarms.rows, now)}
            alerts={!detector || alerts.problem ? null : after(f, alerts.rows, now)}
            busy={alerts.rows.find((a) => a.raised_at < f.started_at && (a.cleared_at ?? now) > f.started_at)} started={started}
            detectorNote={!detector ? "not connected yet" : alerts.problem} />
        ))}
      </div>

      <h2 className="next">Vector-based alerts now</h2>
      {settling && !detector?.alerts.length && (
        <p className="notice">The plant started at {when(started)} and is still settling. Until about {when(started + SETTLES_S)} a vector-based alert may come with nothing broken.</p>
      )}
      <p>
        {!detector ? "Not connected yet." : <><b>{STATES[detector.state] ?? detector.state}</b>{detector.why && ` (${detector.why})`}.{" "}
          {detector.distance !== null && <span className="quiet">How unusual the readings are: {detector.distance.toFixed(1)}. Five minutes in a row above {detector.limit.toFixed(1)} raise an alert.</span>}</>}
      </p>
      {detector?.alerts.map((a) => <AlertCard key={a.id} alert={a} live={live} faults={faults && all} started={started} />)}
    </div>
  );
}

function Line({ fault, now, alarms, alerts, detectorNote, mixed, busy, started }) {
  const end = fault.cleared_at ?? now;
  const length = Math.max(1, end - fault.started_at);
  const none = fault.cleared_at ? "Nothing before the fault was cleared" : "Nothing yet";
  const lane = { from: fault.started_at, length };
  return (
    <section className="line-of">
      <header>
        <b>{fault.name}: {place(fault.target)}</b>
        <span className="quiet">{Math.round(fault.severity * 100)}% severity, {fault.cleared_at ? `cleared after ${lasted(length)}` : `still broken after ${lasted(length)}`}</span>
      </header>
      <Lane {...lane} name="Basic alarms" events={alarms} none={none}
        note={alarms === null ? "Alarm history can't be reached" : null} say={(a) => a.description} look={(a) => a.severity} />
      <Lane {...lane} name="Vector-based alerts" events={alerts}
        none={busy ? `No new alert can come for this fault: one was already on since ${when(busy.raised_at)}${fromStartUp(busy.raised_at, started) ? ", most likely from the start-up" : ""}` : none}
        note={alerts === null ? detectorNote : null} look={() => "detector"}
        say={(a) => a.summary + (guess(a) ? ` Its guess: “${guess(a)}”.` : "")} />
      <div className="lane ends"><span /><div><span>Began {when(fault.started_at)}</span><span>{fault.cleared_at ? `Cleared ${when(end)}` : "Now"}</span></div></div>
      {mixed && <small>Another fault was there at the same time or in the 5 minutes before, so these may belong to that one.</small>}
    </section>
  );
}

const NAMED = 3; // how many marks are written out beside the bar

function Lane({ name, events, from, length, none, note, say, look }) {
  const tip = (e) => `${KINDS[look(e)]} after ${lasted(e.raised_at - from)}: ${say(e)}`;
  const more = (events?.length ?? 0) - NAMED;
  return (
    <div className="lane">
      <span>{name}</span>
      <div className={`track ${events ? "" : "off"}`}>
        {events?.map((e) => {
          const at = Math.min(1, (e.raised_at - from) / length);
          return (
            <i key={e.id} tabIndex={0} role="img" aria-label={tip(e)} className={at > 0.5 ? "right" : ""} style={{ left: `${(at * 100).toFixed(2)}%` }}>
              <Mark kind={look(e)} /><span className="tip" aria-hidden="true">{tip(e)}</span>
            </i>
          );
        })}
      </div>
      {events?.length ? (
        <ol className="noticed">
          {events.slice(0, NAMED).map((e) => <li key={e.id}><Mark kind={look(e)} /><span><b>After {lasted(e.raised_at - from)}:</b> {say(e)}</span></li>)}
          {more > 0 && <li><span className="quiet">and {more} more, on the bar</span></li>}
        </ol>
      ) : <span>{note ?? none}</span>}
    </div>
  );
}
