import { useEffect, useState } from "react";
import { fromStartUp, startedAt } from "./caught.js";
import { show, when } from "./format.js";

const STATE = {
  unacked: "Active, not acknowledged",
  acked: "Active, acknowledged",
  cleared: "Cleared, not acknowledged",
  normal: "Over",
};

/** Severity by shape as well as color. Hollow once the problem has gone, and
 * blinking until someone acknowledges it. */
export function Badge({ alarm }) {
  const critical = alarm.severity === "critical";
  return (
    <g className={`badge ${alarm.severity} ${alarm.state}`}>
      <path d={critical ? "M0 -11 L11 0 L0 11 L-11 0 Z" : "M0 -10 L11 9 L-11 9 Z"} />
      <text y={critical ? 5 : 7} textAnchor="middle">!</text>
    </g>
  );
}

export function Icon({ alarm }) {
  return <svg className="icon" viewBox="-13 -13 26 26" aria-hidden="true"><Badge alarm={alarm} /></svg>;
}

function Acknowledge({ alarm, live }) {
  const [failed, setFailed] = useState(false);
  if (alarm.state !== "unacked" && alarm.state !== "cleared") return null;
  return (
    <button className="ack" disabled={!live.siteLink}
      onClick={async () => setFailed(!(await live.acknowledge(alarm.id)))}>
      {failed ? "Failed, try again" : "Acknowledge"}
    </button>
  );
}

/** Always one row high, so the picture doesn't jump when an alarm arrives. */
export function AlarmBar({ live, onOpen, onTimeline }) {
  const { alarms, detector, siteLink } = live;
  const alert = detector?.alerts[0];
  const top = alarms?.[0];
  const lost = live.info.filter((p) => live.points[p.id]?.quality !== "good").length;
  return (
    <div className="bar" role="status">
      {top && siteLink && (
        <div className={`top ${top.state === "cleared" ? "over" : top.severity}`}>
          <Icon alarm={top} />
          <b>{top.state === "cleared" ? "Cleared" : top.severity === "critical" ? "Critical" : "Warning"}: {top.description}</b>
          <span>{when(top.raised_at)}</span>
          <Acknowledge key={top.id} alarm={top} live={live} />
          {alarms.length > 1 && <button onClick={onOpen}>{alarms.length - 1} more</button>}
        </div>
      )}
      {!siteLink && <div className="top warning"><b>⚠ Site server lost. Alarms can't be shown, and nothing here is live.</b></div>}
      {siteLink && !top && <span className="quiet">{alarms ? "✓ No alarms" : "Waiting for the alarm list"}</span>}
      {alert && (
        <button className="alert" onClick={onTimeline} title={`Vector-based alert: these readings don't look like normal operation. ${alert.summary}`}>● Vector-based alert since {when(alert.raised_at)}{fromStartUp(alert.raised_at, startedAt(live)) && ", likely start-up"}</button>
      )}
      {siteLink && lost > 0 && <span className="lost">⚠ {lost} of {live.info.length} values are not live</span>}
    </div>
  );
}

/** Short cards for the part you clicked. */
export function PartAlarms({ alarms, live }) {
  return alarms.map((a) => (
    <div key={a.id} className={`card ${a.severity}`}>
      <Icon alarm={a} />
      <div>
        <b>{a.description}</b>
        <small>{STATE[a.state]} · {when(a.raised_at)}{a.no_data && " · held, because its reading is lost"}</small>
        <Acknowledge alarm={a} live={live} />
      </div>
    </div>
  ));
}

function reading(alarm, live) {
  if (alarm.value === null) return "";
  const units = live.info.find((p) => p.id === alarm.point)?.units;
  return show({ value: units ? alarm.value : alarm.value > 0 }, units);
}

/** The rule in words, such as "above 80.6°F for 30 s". */
function because(rule, live) {
  if (!rule) return "";
  const units = live.info.find((p) => p.id === rule.point)?.units;
  const limit = rule.limit === null ? "" : show({ value: rule.limit }, units);
  const what = {
    high: `${rule.point} above ${limit}`,
    low: `${rule.point} below ${limit}`,
    mismatch: `${rule.point} more than ${limit} from ${rule.other}`,
    frozen: `${rule.point} exactly the same`,
    is: `${rule.point} is ${rule.value ? "on" : "off"}`,
    lost: `any ${rule.point.replace(/\.$/, "")} reading lost`,
  }[rule.check];
  return `${what} for ${rule.delay} s`;
}

function Rows({ alarms, rules, live, past }) {
  return (
    <table>
      <thead>
        <tr><th>Severity</th><th>Alarm</th><th>State</th><th className="num">Raised</th><th className="num">Cleared</th><th className="num">Reading then</th><th>Rule</th>{!past && <th></th>}</tr>
      </thead>
      <tbody>
        {alarms.map((a) => (
          <tr key={a.id}>
            <td className="nowrap"><Icon alarm={a} /> {a.severity}</td>
            <td>{a.description}</td>
            <td>{STATE[a.state]}{a.no_data && ". Held: its reading is lost"}</td>
            <td className="num nowrap">{when(a.raised_at)}</td>
            <td className="num nowrap">{a.cleared_at ? when(a.cleared_at) : ""}</td>
            <td className="num nowrap">{reading(a, live)}</td>
            <td>{because(rules[a.rule], live)}</td>
            {!past && <td><Acknowledge alarm={a} live={live} /></td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function AlarmList({ live }) {
  const { alarms, siteLink } = live;
  const [rules, setRules] = useState({});
  const [past, setPast] = useState({ rows: null, problem: null });

  useEffect(() => {
    fetch("/api/alarms/rules").then((r) => r.json())
      .then((all) => setRules(Object.fromEntries(all.map((r) => [r.id, r])))).catch(() => {});
  }, [siteLink]);

  useEffect(() => {
    let current = true;
    const load = async () => {
      try {
        const reply = await fetch("/api/alarms/history");
        if (!reply.ok) throw new Error(reply.status === 503 ? "The database can't be reached, so past alarms can't be shown." : "Past alarms could not be loaded.");
        const rows = await reply.json();
        if (current) setPast({ rows, problem: null });
      } catch (err) {
        if (current) setPast({ rows: null, problem: err instanceof TypeError ? "The site server isn't answering." : err.message });
      }
    };
    load();
    const again = setInterval(load, 5000); // the database is written a moment after the live list
    return () => { current = false; clearInterval(again); };
  }, [alarms]);

  const over = past.rows?.filter((a) => a.state === "normal");
  return (
    <div className="scroll pad">
      <h2>Now</h2>
      {!siteLink ? <p className="empty">The site server isn't answering, so current alarms are unknown.</p>
        : !alarms ? <p className="empty">Waiting for the alarm list.</p>
        : alarms.length === 0 ? <p className="empty">No alarms.</p>
        : <Rows alarms={alarms} rules={rules} live={live} />}
      <h2>Over, in the last 24 hours</h2>
      {past.problem ? <p className="empty">{past.problem}</p>
        : !over ? <p className="empty">Loading.</p>
        : over.length === 0 ? <p className="empty">None.</p>
        : <Rows alarms={over} rules={rules} live={live} past />}
    </div>
  );
}
