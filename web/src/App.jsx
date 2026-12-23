import { useState } from "react";
import { AlarmBar, AlarmList } from "./Alarms.jsx";
import Ask from "./Ask.jsx";
import SeenBefore from "./SeenBefore.jsx";
import Details from "./Details.jsx";
import FaultPanel from "./FaultPanel.jsx";
import { LogicView } from "./Logic.jsx";
import Plant from "./Plant.jsx";
import PointTable from "./PointTable.jsx";
import Timeline from "./Timeline.jsx";
import { useLive } from "./useLive.js";

function Link({ name, up }) {
  return <span className={up ? "link" : "link down"}>{up ? "✓" : "⚠"} {name} {up ? "connected" : "LOST"}</span>;
}

export default function App() {
  const live = useLive();
  const [view, setView] = useState("plant");
  const [picked, setPicked] = useState("CRAH-1");
  const [side, setSide] = useState("part");
  const count = live.alarms?.length ? ` (${live.alarms.length})` : "";

  return (
    <main>
      <header>
        <h1>Cooling Lab <small>simulated plant</small></h1>
        <nav>
          {[["plant", "Plant"], ["alarms", "Alarms" + count], ["logic", "Logic"], ["timeline", "Timeline"], ["seen", "Seen before?"], ["ask", "Ask"], ["points", "All points"]].map(([id, name]) => (
            <button key={id} aria-pressed={view === id} onClick={() => setView(id)}>{name}</button>
          ))}
        </nav>
        <Link name="Site server" up={live.siteLink} />
        {live.siteLink
          ? <Link name="Controller" up={live.controllerLink} />
          : <span className="link">Controller: can't tell</span>}
      </header>
      <AlarmBar live={live} onOpen={() => setView("alarms")} onTimeline={() => setView("timeline")} />

      {view === "points" && <PointTable live={live} />}
      {view === "alarms" && <AlarmList live={live} />}
      {view === "logic" && <LogicView live={live} />}
      {view === "timeline" && <Timeline live={live} onBreak={() => { setView("plant"); setSide("faults"); }} />}
      {view === "seen" && <SeenBefore />}
      {view === "ask" && <Ask />}
      {view === "plant" && (
        <div className="work">
          <Plant live={live} picked={picked} onPick={(id) => { setPicked(id); setSide("part"); }} />
          <aside aria-label={side === "part" ? "Details" : "Faults"}>
            <nav className="sides">
              <button aria-pressed={side === "part"} onClick={() => setSide("part")}>Details</button>
              <button aria-pressed={side === "faults"} onClick={() => setSide("faults")}>Break something</button>
            </nav>
            {side === "part" ? <Details key={picked} picked={picked} live={live} /> : <FaultPanel />}
          </aside>
        </div>
      )}
    </main>
  );
}
