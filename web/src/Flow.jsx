import { useEffect, useRef } from "react";

/**
 * Moving air or water along a path. All flows share one animation loop, and
 * each moves by shifting its dash pattern, which stays cheap with many flows.
 *
 * `speed` is 0 to 100. Movement is a claim that something is flowing, so pass
 * 0 when that isn't known.
 */
const flows = new Set();
const stillPlease = window.matchMedia("(prefers-reduced-motion: reduce)");
let last = 0, frame = 0;

function tick(now) {
  const dt = Math.min(now - last, 100) / 1000;
  last = now;
  for (const f of flows) {
    f.pace += (f.target - f.pace) * Math.min(1, dt * 2); // ease to a new speed
    if (f.target === 0 && f.pace < 0.5) f.pace = 0;
    if (f.pace === 0 || stillPlease.matches) continue;
    f.at = (f.at + f.pace * f.gain * dt) % f.period;
    f.el.setAttribute("stroke-dashoffset", -f.at);
  }
  frame = requestAnimationFrame(tick);
}

const STYLE = {
  air: { band: 22, line: 5, dash: [0.1, 24], gain: 1.5 }, // round caps turn tiny dashes into dots
  water: { band: 11, line: 4, dash: [9, 15], gain: 1.1 },
};

export default function Flow({ d, color, speed, kind = "air" }) {
  const el = useRef(null);
  const me = useRef(null);
  const s = STYLE[kind];

  useEffect(() => {
    const flow = { el: el.current, at: 0, pace: 0, target: 0, gain: s.gain, period: s.dash[0] + s.dash[1] };
    me.current = flow;
    flows.add(flow);
    if (flows.size === 1) {
      last = performance.now();
      frame = requestAnimationFrame(tick);
    }
    return () => {
      flows.delete(flow);
      if (flows.size === 0) cancelAnimationFrame(frame);
    };
  }, [s]);
  useEffect(() => { me.current.target = speed; }, [speed]);

  return (
    <g fill="none" stroke={color} strokeLinejoin="round" className={`flow ${kind}`}>
      <path d={d} strokeWidth={s.band} className="band" />
      <path ref={el} d={d} strokeWidth={s.line} strokeLinecap="round" strokeDasharray={s.dash.join(" ")} className="dots" />
    </g>
  );
}
