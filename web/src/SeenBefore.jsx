import { useEffect, useState } from "react";

async function get(path) {
  const reply = await fetch(path);
  const found = await reply.json();
  if (!reply.ok) throw new Error(typeof found.detail === "string" ? found.detail : "The search can't take that text.");
  return found;
}
const inWords = (err) => (err instanceof TypeError ? "The site server isn't answering." : err.message);

/** Past incidents like the present alarms, or like a description someone types. */
export default function SeenBefore() {
  const [now, setNow] = useState(null);
  const [asked, setAsked] = useState(null);
  const [text, setText] = useState("");
  const [problem, setProblem] = useState(null);

  useEffect(() => {
    if (asked) return;
    let current = true;
    const load = () => get("/api/incidents/now").then(
      (found) => { if (current) { setNow(found); setProblem(null); } },
      (err) => { if (current) { setNow(null); setProblem(inWords(err)); } },
    );
    load();
    const again = setInterval(load, 5000);
    return () => { current = false; clearInterval(again); };
  }, [asked]);

  const search = async (e) => {
    e.preventDefault();
    if (text.trim().length < 3) return;
    try {
      setAsked(await get(`/api/incidents/search?${new URLSearchParams({ text: text.trim() })}`));
      setProblem(null);
    } catch (err) {
      setProblem(inWords(err));
    }
  };
  const found = asked ?? now;

  return (
    <div className="scroll pad ask-tab">
      <h2>Have we seen this before?</h2>
      <p className="made-up"><b>These past incidents are made up for this lab.</b> The dates, readings, notes and repairs are examples. None happened at a real site.</p>
      {problem && <p className="problem" role="alert">⚠ {problem}</p>}
      <form onSubmit={search}>
        <input aria-label="Describe what you see" value={text} maxLength={500} onChange={(e) => setText(e.target.value)} placeholder="CRAH-1 fan stopped and zone A is getting hot" />
        <button disabled={text.trim().length < 3}>Search</button>
        {asked && <button type="button" onClick={() => { setAsked(null); setText(""); }}>Back to right now</button>}
      </form>
      {found && !found.text && <p>No basic alarm is listed, and no vector-based alert is on (those flag readings that don't look like normal operation). So there is nothing to compare. You can still describe something yourself.</p>}
      {found?.text && (
        <>
          <h3>{asked ? `Most like “${asked.text}”` : "Most like what is happening right now"}</h3>
          {!asked && <p className="quiet">Compared with: {found.text}.</p>}
          {!found.seen_before && <p><b>Nothing in the record is much like this.</b> These are only the nearest.</p>}
          {found.incidents.map((i) => <Incident key={i.id} incident={i} />)}
        </>
      )}
    </div>
  );
}

function Incident({ incident: i }) {
  return (
    <article className="card incident">
      <h4>{i.title} <small>{i.id}, {i.when}, {i.where}</small></h4>
      {i.same_alarms.length > 0 && <p className="quiet">Had the same alarms: {i.same_alarms.join(", ")}</p>}
      <dl>
        <dt>Seen</dt><dd>{i.saw}</dd>
        <dt>Found</dt><dd>{i.notes}</dd>
        <dt>Fix</dt><dd>{i.fix}</dd>
      </dl>
    </article>
  );
}
