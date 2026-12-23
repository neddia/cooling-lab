#!/usr/bin/env python3
"""Normal controls against the optimizer: same physics, weather, IT load and
sensor noise. No networking, so a day takes seconds.

    python tools/compare_optimizer.py            days, held conditions and wrong-guess checks
    python tools/compare_optimizer.py --quick    one day

Energy comes from the simulated plant itself, after a warm-up of 2 hours.
"""

import random
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from services.common.points import load  # noqa: E402
from services.common.sample import GOOD, Sample  # noqa: E402
from services.controller.logic import PlantControl  # noqa: E402
from services.controller.optimizer import Settings  # noqa: E402
from services.simulator.physics import Plant  # noqa: E402

POINTS = [p for d in load()[0].values() for p in d.points]
NOISE = {p.id: p.noise for p in POINTS}
COMMANDS = {p.id: p.default == "active" if p.is_binary else p.default for p in POINTS if p.is_output}
WARM_UP_S = 7200
PARTS = {"chiller": ["METERS.CH1_KW"], "fans": ["METERS.CRAH1_KW", "METERS.CRAH2_KW"],
         "pump": ["METERS.PUMP_KW"], "IT": ["METERS.IT_A_KW", "METERS.IT_B_KW"]}


def run(how: str, hours: float = 24, catalog: dict | None = None, **plant) -> dict:
    """how: normal, optimizer, or normal controls with other constants, as water/aisle/valve target/pump minimum."""
    random.seed(1)
    plant, control, commands = Plant(**plant), PlantControl(), dict(COMMANDS)
    if how == "optimizer":
        control.optimizer.enabled = True
        control.optimizer.catalog = replace(control.optimizer.catalog, **(catalog or {}))
    elif how != "normal":
        constant = Settings(*map(float, how.split("/")))
        control.optimizer.normal = control.optimizer.now = constant
    kwh, peak, active, chws, aisle, low_flow = dict.fromkeys(PARTS, 0.0), 0.0, 0, 0.0, 0.0, 1e9
    plant.step(1.0)
    seconds = int(hours * 3600)
    for second in range(WARM_UP_S + seconds):
        truth = plant.sensors()
        noisy = {id: v if isinstance(v, bool) else v + random.gauss(0, NOISE[id]) for id, v in truth.items()}
        noisy |= commands
        result = control.scan(lambda id: Sample(noisy[id], GOOD, 0.0), {}, 1.0)
        commands |= {id: o.value for id, o in result.outputs.items()}
        plant.drive(commands)
        plant.step(1.0)
        if second >= WARM_UP_S:
            for part, ids in PARTS.items():
                kwh[part] += sum(truth[id] for id in ids) / 3600
            peak = max(peak, truth["HALL.A_CAT"], truth["HALL.B_CAT"])
            low_flow = min(low_flow, truth["CHWP-1.FLOW"])
            active += control.optimizer.active
            chws += control.settings.chilled_water_f / seconds
            aisle += control.settings.cold_aisle_f / seconds
    return kwh | {"peak": peak, "active": active / seconds, "chws": chws, "aisle": aisle, "low_flow": low_flow}


def cooling(r: dict) -> float:
    return r["chiller"] + r["fans"] + r["pump"]


def total(r: dict) -> float:
    return cooling(r) + r["IT"]


def show(name: str, base: dict, new: dict, hours: float) -> None:
    saved, chips = cooling(base) - cooling(new), new["IT"] - base["IT"]
    print(f"{name:34} {cooling(base)/hours:7.1f} {cooling(new)/hours:7.1f} {saved/hours:+7.2f} {chips/hours:+7.2f} "
          f"{(saved-chips)/hours:+7.2f} {100*(saved-chips)/cooling(base):+6.1f}%  {new['chws']:5.1f} {new['aisle']:5.1f} "
          f"{new['peak']:5.1f} {new['low_flow']:4.0f} {100*new['active']:4.0f}%", flush=True)


def main() -> None:
    jobs = {}  # name: (hours, plant settings, the ways to run it)
    for seed in [1] if "--quick" in sys.argv else [1, 2, 3, 4]:
        jobs[f"day, seed {seed}"] = (24, {"seed": seed}, {"optimizer": {}})
    if "--quick" not in sys.argv:
        for load_kw in (80, 130, 170, 200):
            for outdoor in (55, 80, 100):
                hold = {"it_kw_a": load_kw, "it_kw_b": load_kw, "outdoor_hold_f": outdoor}
                jobs[f"held {2*load_kw} kW IT, {outdoor} F outside"] = (4, hold, {"optimizer": {}})
        jobs["constants"] = (24, {"seed": 1}, {way: {} for way in (
            "60/72/80/75", "58/71/85/45", "59/71/85/45", "57/72/90/45", "58/71/90/45", "58/72/90/45", "59/71/90/45")})
        for load_kw in (80, 200):  # the best of those constants, away from the day they were chosen for
            for outdoor in (55, 80, 100):
                hold = {"it_kw_a": load_kw, "it_kw_b": load_kw, "outdoor_hold_f": outdoor}
                jobs[f"best constant, {2*load_kw} kW IT, {outdoor} F"] = (4, hold, {"58/71/90/45": {}})
        jobs["wrong guesses"] = (24, {"seed": 1}, {
            "chiller gain 0.5x": {"chiller_per_f": 0.0075}, "chiller gain 1.5x": {"chiller_per_f": 0.0225},
            "chip extra 0x": {"chips_per_f": 0.0}, "chip extra 2x": {"chips_per_f": 0.005},
            "pump flow 0.8x": {"coil_gpm": 93.0}, "pump flow 1.2x": {"coil_gpm": 139.0}})
    print("Constants are water F / cold aisle F / valve target % / pump minimum %. They and the wrong guesses use day 1, unless a load is given.\n")
    print(f"{'average kW':34} {'cooling':>7} {'cooling':>7} {'cooling':>7} {'extra':>7} {'net':>7} {'net/':>7}  "
          f"{'mean':>5} {'mean':>5} {'peak':>5} {'min':>4} {'time':>5}")
    print(f"{'':34} {'normal':>7} {'new':>7} {'saved':>7} {'chip':>7} {'saved':>7} {'cooling':>7}  "
          f"{'water':>5} {'aisle':>5} {'aisle':>5} {'GPM':>4} {'on':>5}")
    with ProcessPoolExecutor(12) as pool:
        waiting = {}
        for name, (hours, plant, ways) in jobs.items():
            normal = pool.submit(run, "normal", hours, **plant)
            waiting[name] = hours, normal, {
                way: pool.submit(run, way if "/" in way else "optimizer", hours, catalog, **plant)
                for way, catalog in ways.items()}
        for name, (hours, normal, ways) in waiting.items():
            for way, new in ways.items():
                show(name if way == "optimizer" or name.startswith("best") else f"  {"constant " + way if "/" in way else way}",
                     normal.result(), new.result(), hours)


if __name__ == "__main__":
    main()
