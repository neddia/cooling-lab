import Flow from "./Flow.jsx";
import { good, quality, split, tempColor } from "./format.js";
import { Badge } from "./Alarms.jsx";
import { CRAHS, IDS, UNIT, alarmParts, partOutputs, crahId, fanPowerId, hallId, itLoadId } from "./plant.js";

/** A label with a live number. Says so in words when it can't be trusted. */
function Reading({ x, y, w = 112, label, id, live, units }) {
  const q = quality(live, id);
  const { number, unit } = split(live.points[id], units);
  const flag = { stale: "STALE", bad: "BAD" }[q];
  return (
    <g transform={`translate(${x} ${y})`} className={`reading ${q}`}>
      <title>{q === "none" ? `${label}: not connected yet` : `${id}: ${q}`}</title>
      <rect width={w} height="42" rx="3" />
      <text x="8" y="15" className="label">{label}</text>
      {q === "none"
        ? <text x="8" y="33" className="off">not connected</text>
        : <text x="8" y="35" className="value">{number}{!flag && <tspan className="unit" dx="2">{unit}</tspan>}</text>}
      {flag && <text x={w - 7} y="16" textAnchor="end" className="flag">⚠</text>}
      {flag && <text x={w - 7} y="35" textAnchor="end" className="flag">{flag}</text>}
    </g>
  );
}

/** Says when something other than normal control is in charge of a part. */
function Takeover({ id, x, y, live }) {
  if (!live.siteLink) return null;
  const winners = partOutputs(id, live.info).map((p) => {
    const array = live.arrays[p.id];
    return array?.quality === "good" && array.levels ? array.levels.findIndex((v) => v !== null) + 1 : 0;
  });
  const words = [winners.includes(5) && "SAFETY", winners.includes(8) && "OVERRIDE"].filter(Boolean);
  return words.map((word, i) => (
    <g key={word} transform={`translate(${x} ${y - i * 21})`} className="takeover">
      <title>{word === "SAFETY" ? "A safety action is in control of this part" : "An operator override is in control of this part"}</title>
      <rect x="-38" width="76" height="19" rx="3" />
      <text y="14" textAnchor="middle">{word}</text>
    </g>
  ));
}

/** Something you can click or reach with the Tab key. `badge` is where its
 * alarm mark goes. */
function Part({ id, label, live, badge, picked, onPick, children }) {
  const pick = () => onPick(id);
  const worst = live.alarms?.find((a) => alarmParts(a).includes(id)); // most urgent comes first
  const alarmed = worst && worst.state !== "cleared" ? ` alarm-${worst.severity}` : "";
  return (
    <g role="button" tabIndex="0" aria-label={worst ? `${label}: ${worst.description}` : label} aria-pressed={picked === id}
      className={(picked === id ? "part picked" : "part") + alarmed} onClick={pick}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } }}>
      {children}
      {worst && <g transform={`translate(${badge[0]} ${badge[1]})`}><title>{worst.description}</title><Badge alarm={worst} /></g>}
    </g>
  );
}

function Fan({ x, y, r, speed }) {
  const blade = `M0 0 L0 ${-r} M0 0 L${r * 0.87} ${r / 2} M0 0 L${-r * 0.87} ${r / 2}`;
  return (
    <g transform={`translate(${x} ${y})`}>
      <circle r={r + 5} />
      <g className={speed > 5 ? "spin" : ""} style={{ animationDuration: `${60 / Math.max(speed, 6)}s` }}>
        <path d={blade} strokeWidth={r / 4} strokeLinecap="round" />
      </g>
    </g>
  );
}

/** Colour that changes along a straight line, such as air crossing a rack. */
function Blend({ id, from, to, x1, y1, x2, y2 }) {
  return (
    <linearGradient id={id} gradientUnits="userSpaceOnUse" x1={x1} y1={y1} x2={x2} y2={y2}>
      <stop offset="0" style={{ stopColor: from }} /><stop offset="1" style={{ stopColor: to }} />
    </linearGradient>
  );
}

const runText = (live, id, on, off) =>
  ({ none: "not connected", good: live.points[id]?.value ? on : off })[quality(live, id)] ?? "status unknown";

const WIDTH = 1200;
// Share of a CRAH's air that stays in its own zone. Not measured: it is how the
// hall is laid out, and only sets how fast the dots move.
const OWN_ZONE_SHARE = 0.7;

/** One CRAH and its zone. Zone B is the same drawing, mirrored by `X`. */
function Side({ tag, zone, mirror, other, live, picked, onPick }) {
  const X = (x) => (mirror ? WIDTH - x : x);
  const box = (x, w) => (mirror ? WIDTH - x - w : x); // left edge of a box
  const path = (points) => "M " + points.map(([x, y]) => `${X(x)} ${y}`).join(" L ");
  const p = (point) => crahId(tag, point);
  const temp = (id) => tempColor(live.points[id]);

  const fan = good(live, p("SF_FBK")) ?? 0;
  const farFan = good(live, crahId(other, "SF_FBK")) ?? 0;
  const zoneAir = OWN_ZONE_SHARE * fan + (1 - OWN_ZONE_SHARE) * farFan;
  const supply = temp(p("SAT")), back = temp(p("RAT"));
  const cold = temp(hallId(zone, "CAT")), hot = temp(hallId(zone, "HAT"));
  const ghost = quality(live, p("SF_FBK")) === "none" ? " ghost" : "";
  const zoneGhost = quality(live, hallId(zone, "CAT")) === "none" ? " ghost" : "";

  // Water through this coil: total flow is measured, the split is not, so
  // only show movement when flow is measured and this valve is known open
  const valve = good(live, p("CHWV_FBK")) ?? 0;
  const water = valve > 1 ? flowPct(live) : 0;
  const chws = temp(IDS.chwSupply), chwr = temp(IDS.chwReturn);

  return (
    <g>
      <defs>
        <Blend id={`coil-${zone}`} from={back} to={supply} x1={0} x2={0} y1={165} y2={215} />
        <Blend id={`rack-${zone}`} from={cold} to={hot} x1={X(412)} x2={X(492)} y1={0} y2={0} />
      </defs>

      <rect x={box(292, 120)} y="92" width="120" height="280" fill={cold} opacity="0.2" />
      <rect x={box(492, 108)} y="62" width="108" height="310" fill={hot} opacity="0.2" />

      <Part id={`ZONE-${zone}`} label={`Zone ${zone}`} live={live} badge={[X(406), 78]} picked={picked} onPick={onPick}>
        <g className={"equipment" + zoneGhost}>
          <rect x={box(412, 80)} y="150" width="80" height="222" rx="3" />
          {Array.from({ length: 11 }, (_, i) => (
            <line key={i} x1={X(420)} x2={X(484)} y1={166 + i * 19} y2={166 + i * 19} />
          ))}
        </g>
        <text x={X(452)} y="84" textAnchor="middle" className="tag">Zone {zone}</text>
      </Part>

      <Part id={tag} label={tag} live={live} badge={[X(150), 104]} picked={picked} onPick={onPick}>
        <g className={"equipment" + ghost}>
          <rect x={box(24, 140)} y="92" width="140" height="280" rx="4" />
          <rect x={box(84, 68)} y="118" width="68" height="16" className="filter" />
          <rect x={box(84, 68)} y="165" width="68" height="50" className="coil" />
          {[0, 1, 2, 3].map((i) => (
            <line key={i} x1={X(84)} x2={X(152)} y1={172 + i * 12} y2={172 + i * 12} />
          ))}
        </g>
        <text x={mirror ? X(24) : 24} y="82" textAnchor={mirror ? "end" : "start"} className="tag">{tag}</text>
      </Part>

      {/* Hot air back to the CRAH, through it, then under the floor */}
      <Flow d={path([[546, 318], [546, 44]])} color={hot} speed={zoneAir} />
      <Flow d={path([[546, 44], [118, 44], [118, 160]])} color={back} speed={fan} />
      <Flow d={path([[118, 160], [118, 262]])} color={`url(#coil-${zone})`} speed={fan} />
      <Flow d={path([[118, 338], [118, 398], [352, 398]])} color={supply} speed={fan} />
      <Flow d={path([[352, 398], [352, 170]])} color={fan > farFan / 4 ? supply : temp(crahId(other, "SAT"))} speed={zoneAir} />
      {[205, 265, 325].map((y) => (
        <Flow key={y} d={path([[366, y], [532, y]])} color={`url(#rack-${zone})`} speed={zoneAir} />
      ))}

      <g className={"equipment" + ghost} style={{ pointerEvents: "none" }}>
        <Fan x={X(118)} y={300} r={26} speed={fan} />
      </g>
      <Takeover id={tag} x={X(118)} y={350} live={live} />

      {/* Chilled water in and out of the coil, with the control valve */}
      <Flow kind="water" d={path([[38, 490], [38, 178], [84, 178]])} color={chws} speed={water} />
      <Flow kind="water" d={path([[84, 203], [62, 203], [62, 462]])} color={chwr} speed={water} />
      <path d={`M${X(62) - 9} 338 h18 l-18 24 h18 z`} className={"valve" + ghost} />

      <Reading x={box(172, 112)} y={92} label="Return air" id={p("RAT")} units={UNIT.temp} live={live} />
      <Reading x={box(172, 112)} y={140} label="Supply air" id={p("SAT")} units={UNIT.temp} live={live} />
      <Reading x={box(172, 112)} y={188} label="Fan speed" id={p("SF_FBK")} units={UNIT.pct} live={live} />
      <Reading x={box(172, 112)} y={236} label="Water valve" id={p("CHWV_FBK")} units={UNIT.pct} live={live} />
      <Reading x={box(172, 112)} y={284} label="Fan power" id={fanPowerId(tag)} units="kW" live={live} />
      <text x={mirror ? X(172) : 172} y="350" textAnchor={mirror ? "end" : "start"} className="note">
        {runText(live, p("SF_STS"), "Fan running", "Fan stopped")}
      </text>

      <Reading x={box(296, 112)} y={98} label="Cold aisle" id={hallId(zone, "CAT")} units={UNIT.temp} live={live} />
      <Reading x={box(494, 104)} y={98} w={104} label="Hot aisle" id={hallId(zone, "HAT")} units={UNIT.temp} live={live} />
      <Reading x={box(494, 104)} y={326} w={104} label="IT load" id={itLoadId(zone)} units="kW" live={live} />
    </g>
  );
}

const FULL_GPM = 280;
const flowPct = (live) => Math.min(100, ((good(live, IDS.pumpFlow) ?? 0) / FULL_GPM) * 100);

/** When one fan does more than the other, its extra air crosses to the other
 * zone under the floor and comes back above the racks. */
function CrossFlow({ live }) {
  const [one, two] = CRAHS.map((c) => good(live, crahId(c.tag, "SF_FBK")));
  if (one === null || two === null || Math.abs(one - two) < 10) return null;
  const fromLeft = one > two;
  const helper = CRAHS[fromLeft ? 0 : 1], helped = CRAHS[fromLeft ? 1 : 0];
  const speed = (1 - OWN_ZONE_SHARE) * Math.abs(one - two);
  const [from, to] = fromLeft ? [352, 848] : [848, 352];
  const [top, topEnd] = fromLeft ? [654, 546] : [546, 654];
  return (
    <g>
      <Flow d={`M ${from} 398 L ${to} 398`} color={tempColor(live.points[crahId(helper.tag, "SAT")])} speed={speed} />
      <Flow d={`M ${top} 44 L ${topEnd} 44`} color={tempColor(live.points[hallId(helped.zone, "HAT")])} speed={speed} />
    </g>
  );
}

/** Pump, chiller and the headers that join them to both CRAHs. */
function WaterLoop({ live, picked, onPick }) {
  const flow = flowPct(live);
  const supply = tempColor(live.points[IDS.chwSupply]);
  const back = tempColor(live.points[IDS.chwReturn]);
  const pump = good(live, IDS.pumpSpeed) ?? 0;
  const chillerOn = good(live, IDS.chillerStatus) ? 60 : 0;
  const pumpGhost = quality(live, IDS.pumpFlow) === "none" ? " ghost" : "";
  const chillerGhost = quality(live, IDS.chillerStatus) === "none" ? " ghost" : "";

  return (
    <g>
      <Flow kind="water" d="M 62 462 L 400 462 L 400 590 L 600 590" color={back} speed={flow} />
      <Flow kind="water" d="M 1138 462 L 400 462" color={back} speed={flow} />
      <Flow kind="water" d="M 860 590 L 910 590 L 910 490 L 1162 490" color={supply} speed={flow} />
      <Flow kind="water" d="M 910 490 L 38 490" color={supply} speed={flow} />
      <text x="640" y="454" textAnchor="middle" className="note">Return water, to the chiller</text>
      <text x="640" y="510" textAnchor="middle" className="note">Supply water, to the CRAHs</text>

      <Part id="CHWP-1" label="Chilled water pump" live={live} badge={[536, 542]} picked={picked} onPick={onPick}>
        <g className={"equipment" + pumpGhost}><Fan x={490} y={590} r={24} speed={pump} /></g>
        <text x="490" y="548" textAnchor="middle" className="tag">Pump</text>
      </Part>
      <Part id="CH-1" label="Chiller" live={live} badge={[676, 538]} picked={picked} onPick={onPick}>
        <g className={"equipment" + chillerGhost}>
          <rect x="600" y="552" width="260" height="84" rx="4" />
          {[650, 730, 810].map((x) => <Fan key={x} x={x} y={590} r={20} speed={chillerOn} />)}
        </g>
        <text x="600" y="544" className="tag">Chiller</text>
        <text x="860" y="544" textAnchor="end" className="note">
          {runText(live, IDS.chillerStatus, "Running", "Stopped")}
        </text>
      </Part>

      <Takeover id="CHWP-1" x={490} y={624} live={live} />
      <Takeover id="CH-1" x={730} y={614} live={live} />

      <Reading x={280} y={544} label="Return water" id={IDS.chwReturn} units={UNIT.temp} live={live} />
      <Reading x={376} y={650} w={106} label="Water flow" id={IDS.pumpFlow} units="GPM" live={live} />
      <Reading x={488} y={650} w={106} label="Pump speed" id={IDS.pumpSpeed} units={UNIT.pct} live={live} />
      <Reading x={264} y={650} w={106} label="Pump power" id={IDS.pumpPower} units="kW" live={live} />
      <Reading x={626} y={650} label="Chiller load" id={IDS.chillerLoad} units={UNIT.pct} live={live} />
      <Reading x={744} y={650} label="Chiller power" id={IDS.chillerPower} units="kW" live={live} />
      <Reading x={924} y={544} label="Supply water" id={IDS.chwSupply} units={UNIT.temp} live={live} />
      <Reading x={924} y={592} label="Setpoint" id={IDS.chwSetpoint} units={UNIT.temp} live={live} />
      <Reading x={1064} y={650} label="Outdoor air" id={IDS.outdoor} units={UNIT.temp} live={live} />
    </g>
  );
}

export default function Plant({ live, picked, onPick }) {
  return (
    <svg className="plant" viewBox={`0 0 ${WIDTH} 704`} role="group" aria-label="Side view of the data hall and its chilled water loop">
      <rect x="10" y="372" width="1180" height="58" className="underfloor" />
      <rect x="10" y="10" width="1180" height="420" className="room" />
      <line x1="600" x2="600" y1="62" y2="372" className="divide" />
      <text x="600" y="425" textAnchor="middle" className="note">Shared space under the floor</text>
      <text x="600" y="27" textAnchor="middle" className="note">Shared return above the racks</text>
      <WaterLoop live={live} picked={picked} onPick={onPick} />
      {CRAHS.map((c, i) => (
        <Side key={c.tag} {...c} mirror={i === 1} other={CRAHS[1 - i].tag} live={live} picked={picked} onPick={onPick} />
      ))}
      <CrossFlow live={live} />
      <Legend />
    </svg>
  );
}

function Legend() {
  return (
    <g transform="translate(24 610)">
      <defs>
        <linearGradient id="scale">
          {[55, 77.5, 100].map((t, i) => (
            <stop key={t} offset={i / 2} style={{ stopColor: tempColor({ value: t, quality: "good" }) }} />
          ))}
        </linearGradient>
      </defs>
      <text y="0" className="note">Air and water temperature</text>
      <rect y="8" width="180" height="10" fill="url(#scale)" />
      <text y="34" className="note">55 °F</text>
      <text x="180" y="34" textAnchor="end" className="note">100 °F</text>
      <rect y="50" width="24" height="10" fill="var(--unknown)" opacity="0.5" />
      <text x="32" y="60" className="note">Gray: no live reading</text>
    </g>
  );
}
