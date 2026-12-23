import { useEffect, useState } from "react";

let base = null; // where the troubleshooter is, once the site server has told us
let last = null; // the last question, so that it is still there after changing tabs

async function call(path, body) {
  if (!base) {
    const config = await fetch("/api/config").then((r) => r.json());
    base = `http://${location.hostname}:${config.ask_port}`;
  }
  const reply = await fetch(base + path, body && {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
  });
  const answer = await reply.json();
  if (!reply.ok) throw new Error(typeof answer.detail === "string" ? answer.detail : "The troubleshooter can't take that question.");
  return answer;
}

const GONE = "The troubleshooter isn't answering.";
const inWords = (err) => (err instanceof TypeError ? GONE : err.message);

const LOOKED = {
  live_values: "Read live values", trend: "Read trends", alarms: "Read the alarms", detector: "Read the vector-based alerts (readings that don't look like normal operation)",
  equipment: "Read how the equipment is connected", control_logic: "Read the control logic", usual_values: "Compared with healthy running",
  past_incidents: "Searched the past incidents (made up)",
};
const VERDICT = { problem: "Something is wrong", normal: "Nothing looks wrong", unsure: "Not sure" };
const CAUSE = {
  fan_fail: "Fan stopped or slow", valve_stuck: "Water valve stuck", filter_clog: "Filter clogged", coil_fouled: "Coil dirty",
  sensor_drift: "Sensor reads wrong", sensor_frozen: "Sensor frozen", hot_air_leak: "Hot air leaking into the cold aisle",
  pump_wear: "Pump losing flow", chiller_fault: "Chiller fault", power_meter_wrong: "Power meter reads wrong",
  device_offline: "Device off the network", controls_unstable: "Control loop unstable", operator_override: "Operator override",
  high_load_or_weather: "Demanding load or weather, nothing broken", other: "Something else",
};
const SUGGESTED = ["Is anything wrong with the cooling right now? If so, what is the most likely cause, and where?", "What is behind the newest alarm?", "Is any sensor reading wrong?"];

export default function Ask() {
  const [status, setStatus] = useState(null);
  const [asked, setAsked] = useState(last);
  const [text, setText] = useState("");
  const [problem, setProblem] = useState(null);
  const working = asked?.state === "working";

  useEffect(() => {
    let current = true;
    const load = () => call("/status").then(
      (s) => { if (current) { setStatus(s); setProblem((p) => (p === GONE ? null : p)); } },
      (err) => { if (current) setProblem(inWords(err)); },
    );
    load();
    const again = setInterval(load, 5000);
    return () => { current = false; clearInterval(again); };
  }, [asked?.state]);

  useEffect(() => {
    last = asked;
    if (!working) return;
    let current = true;
    const again = setTimeout(async () => {
      try {
        const now = await call(`/questions/${asked.id}`);
        if (current) { setAsked(now); setProblem(null); }
      } catch (err) {
        if (!current) return;
        setProblem(inWords(err));
        setAsked(err instanceof TypeError ? { ...asked } : { ...asked, state: "failed", problem: err.message });
      }
    }, 1000);
    return () => { current = false; clearTimeout(again); };
  }, [asked, working]);

  const send = async (question) => {
    try {
      setAsked(await call("/questions", { question }));
      setProblem(null);
      setText("");
    } catch (err) {
      setProblem(inWords(err));
    }
  };
  const ready = status?.ready && !working;

  return (
    <div className="scroll pad ask-tab">
      <h2>Ask about the plant</h2>
      <p className="empty">An AI model looks things up and answers. It can only read: it can't send a command, acknowledge an alarm or see the fault buttons. It can be wrong, so check the readings it cites.</p>
      {problem && <p className="problem" role="alert">⚠ {problem}</p>}
      {status && !status.ready && <p className="problem" role="alert">⚠ {status.why}</p>}
      <form onSubmit={(e) => { e.preventDefault(); if (text.trim().length > 2) send(text.trim()); }}>
        <input aria-label="Your question" value={text} maxLength={500} disabled={!ready} onChange={(e) => setText(e.target.value)} placeholder="Why is zone A getting warmer?" />
        <button disabled={!ready || text.trim().length < 3}>Ask</button>
      </form>
      <div className="suggested">
        {SUGGESTED.map((q) => <button key={q} disabled={!ready} onClick={() => send(q)}>{q}</button>)}
      </div>
      {status?.paid && <p className="quiet">${status.paid.spent_today_usd.toFixed(2)} of ${status.paid.daily_limit_usd.toFixed(2)} used today.</p>}

      {asked && (
        <section>
          <h3>{asked.question}</h3>
          <ol className="looked">
            {asked.steps.map((s, i) => <li key={i}>{LOOKED[s.tool] ?? s.tool}<span className="quiet">{details(s.input)}</span></li>)}
            {working && <li className="quiet">Working…</li>}
          </ol>
          {asked.state === "failed" && <p className="problem" role="alert">⚠ {asked.problem}</p>}
          {asked.reply && <Reply reply={asked.reply} />}
        </section>
      )}
    </div>
  );
}

const details = (input) => {
  const said = Object.entries(input).map(([k, v]) => (k === "hours" ? `last ${v} h` : [v].flat().join(", "))).join("; ");
  return said && ` ${said}`;
};

function Reply({ reply }) {
  return (
    <>
      <p className="verdict"><b>{VERDICT[reply.verdict]}.</b> {reply.answer}</p>
      {reply.problems.length > 0 && (
        <p className="problem" role="alert">⚠ Don't rely on this answer. These citations don't match what was read: {reply.problems.join(" ")}</p>
      )}
      {reply.causes.length > 0 && (
        <table>
          <thead><tr><th>Possible cause</th><th>Where</th><th>Confidence</th><th>Why</th></tr></thead>
          <tbody>
            {reply.causes.map((c, i) => <tr key={i}><td>{CAUSE[c.cause] ?? c.cause}</td><td className="nowrap">{c.where}</td><td>{c.confidence}</td><td>{c.why}</td></tr>)}
          </tbody>
        </table>
      )}
      {reply.not_sure && <p><b>Not sure about:</b> {reply.not_sure}</p>}
      {reply.next_check && <p><b>Check next:</b> {reply.next_check}</p>}
      <h3>The readings behind it</h3>
      <table>
        <thead><tr><th></th><th>What was read</th><th>What the AI takes from it</th></tr></thead>
        <tbody>
          {reply.evidence.map((e, i) => <tr key={i}><td>{e.reading}</td><td>{reply.facts[e.reading] ?? "Never looked up"}</td><td>{e.says}</td></tr>)}
        </tbody>
      </table>
    </>
  );
}
