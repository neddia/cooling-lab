"""The alarm states, and above all: lost data must never clear an alarm."""

from services.common.points import load
from services.common.sample import BAD, GOOD, STALE, Sample
from services.site.alarms import Alarm, AlarmEngine, Rule, load_rules

HOT = Rule("HALL.HOT", "Too hot", "warning", "high", "HALL.A_CAT", delay=10, limit=80.0, deadband=1.0)
LOST = Rule("HALL.LOST", "No data", "critical", "lost", "HALL.", delay=5)


class Bench:
    """An engine with a hand-turned clock, scanning once a second."""

    def __init__(self, *rules: Rule):
        self.engine = AlarmEngine(list(rules))
        self.now = 1000.0

    def run(self, seconds: int, quality: str = GOOD, alive: str = GOOD, **values) -> None:
        for _ in range(seconds):
            self.now += 1
            samples = {
                id.replace("__", "."): Sample(None if quality == BAD else v, quality, self.now)
                for id, v in values.items()
            }
            samples["CTRL.HEARTBEAT"] = Sample(1, alive, self.now)
            self.engine.scan(samples, self.now)

    def state(self, rule: Rule) -> str:
        alarm = self.engine.current.get(rule.id)
        return alarm.state if alarm else "normal"

    def ack(self, rule: Rule) -> None:
        assert self.engine.acknowledge(self.engine.current[rule.id].id, self.now)


def test_every_rule_uses_real_points_and_every_device_is_watched():
    devices, own = load()
    ids = {p.id for d in devices.values() for p in d.points} | {p.id for p in own} | {"SITE.RECORDING"}
    rules = load_rules()
    assert len({r.id for r in rules}) == len(rules)
    for r in rules:
        assert r.severity in ("critical", "warning") and "{}" not in r.id + r.description
        if r.check == "lost":
            assert any(id.startswith(r.point) for id in ids), r.id
            continue
        assert {r.point, *r.when, *([r.other] if r.other else [])} <= ids, r.id
        assert r.check in ("high", "low", "mismatch", "is", "frozen")
        assert r.check == "frozen" or (r.value if r.check == "is" else r.limit) is not None, r.id
    watched = {r.point for r in rules if r.check == "lost"}
    assert {f"{name}." for name in devices} | {"CTRL."} <= watched


def test_delay_must_pass_without_a_break():
    b = Bench(HOT)
    b.run(9, HALL__A_CAT=85.0)
    b.run(1, HALL__A_CAT=75.0)
    b.run(9, HALL__A_CAT=85.0)
    assert b.state(HOT) == "normal"
    b.run(1, HALL__A_CAT=85.0)
    assert b.state(HOT) == "unacked"


def test_deadband_then_clear_then_acknowledge():
    b = Bench(HOT)
    b.run(11, HALL__A_CAT=85.0)
    b.run(5, HALL__A_CAT=79.5)  # under the limit, inside the deadband
    assert b.state(HOT) == "unacked"
    b.run(1, HALL__A_CAT=78.9)
    assert b.state(HOT) == "cleared"  # still listed: nobody has seen it
    b.ack(HOT)
    assert b.state(HOT) == "normal"


def test_acknowledge_then_clear():
    b = Bench(HOT)
    b.run(11, HALL__A_CAT=85.0)
    b.ack(HOT)
    assert b.state(HOT) == "acked"
    b.run(1, HALL__A_CAT=70.0)
    assert b.state(HOT) == "normal"


def test_lost_data_never_clears_an_alarm():
    for quality in (STALE, BAD):
        b = Bench(HOT, LOST)
        b.run(11, HALL__A_CAT=85.0)
        first = b.engine.current[HOT.id]
        # Even if the last value left behind looks perfectly normal
        b.run(60, quality=quality, HALL__A_CAT=70.0)
        assert b.engine.current[HOT.id] is first and first.active
        assert b.engine.no_data == {HOT.id}
        assert b.state(LOST) == "unacked"
        b.run(1, HALL__A_CAT=70.0)
        assert b.state(HOT) == "cleared" and not b.engine.no_data


def test_lost_data_neither_raises_nor_counts_toward_the_delay():
    b = Bench(HOT)
    b.run(5, HALL__A_CAT=85.0)
    b.run(60, quality=STALE, HALL__A_CAT=85.0)
    assert b.state(HOT) == "normal"
    b.run(3, HALL__A_CAT=85.0)
    assert b.state(HOT) == "normal"
    b.run(3, HALL__A_CAT=85.0)
    assert b.state(HOT) == "unacked"


def test_data_gets_time_to_arrive_after_a_start_but_only_once():
    b = Bench(LOST)
    b.run(29, quality=BAD, HALL__A_CAT=0.0)
    assert b.state(LOST) == "normal"
    b.run(1, HALL__A_CAT=75.0)
    b.run(5, quality=STALE, HALL__A_CAT=75.0)
    assert b.state(LOST) == "unacked"  # from now on, 5 s is enough

    b = Bench(LOST)
    b.run(31, quality=BAD, HALL__A_CAT=0.0)
    assert b.state(LOST) == "unacked"  # it never arrived at all


def test_losing_the_controller_does_not_blame_or_clear_the_devices():
    b = Bench(LOST)
    b.run(1, HALL__A_CAT=75.0)
    b.run(60, quality=STALE, alive=STALE, HALL__A_CAT=75.0)
    assert b.state(LOST) == "normal"
    b.run(6, quality=STALE, HALL__A_CAT=75.0)
    assert b.state(LOST) == "unacked"
    b.run(60, quality=STALE, alive=STALE, HALL__A_CAT=75.0)
    assert b.state(LOST) == "unacked"


def test_mismatch_and_conditions():
    follow = Rule("F.M", "", "warning", "mismatch", "F.FBK", 2, limit=10, deadband=3, other="F.CMD", when={"F.EN": True})
    fail = Rule("F.F", "", "critical", "is", "F.STS", 2, value=False, when={"F.EN": True, "F.CMD": 10})
    b = Bench(follow, fail)
    b.run(5, F__FBK=0.0, F__CMD=50.0, F__STS=False, F__EN=False)
    assert (b.state(follow), b.state(fail)) == ("normal", "normal")
    b.run(5, F__FBK=0.0, F__CMD=5.0, F__STS=False, F__EN=True)
    assert (b.state(follow), b.state(fail)) == ("normal", "normal")
    b.run(5, F__FBK=0.0, F__CMD=50.0, F__STS=False, F__EN=True)
    assert (b.state(follow), b.state(fail)) == ("unacked", "unacked")


def test_frozen_sensor():
    frozen = Rule("HALL.F", "Stuck", "warning", "frozen", "HALL.A_CAT", delay=10)
    b = Bench(frozen)
    b.run(9, HALL__A_CAT=72.1)
    b.run(1, HALL__A_CAT=72.2)  # one small change starts the count again
    b.run(9, HALL__A_CAT=72.2)
    assert b.state(frozen) == "normal"
    b.run(30, quality=STALE, HALL__A_CAT=72.2)  # lost is not the same as frozen
    assert b.state(frozen) == "normal"
    b.run(1, HALL__A_CAT=72.2)
    assert b.state(frozen) == "unacked"
    b.run(1, HALL__A_CAT=72.3)
    assert b.state(frozen) == "cleared"


def test_restart_carries_on_with_the_same_alarm():
    old = Alarm(HOT.id, raised_at=500.0, value=85.0, acked_at=510.0)
    # The database was slow, so the new engine has already raised it again
    b = Bench(HOT)
    b.run(11, HALL__A_CAT=85.0)
    duplicate = b.engine.current[HOT.id].id
    b.engine.restore([old])
    assert b.engine.current[HOT.id].id == old.id and b.state(HOT) == "acked"
    assert duplicate not in b.engine.changed


def test_restart_with_no_data_keeps_the_alarm():
    b = Bench(HOT)
    b.engine.restore([Alarm(HOT.id, raised_at=500.0, value=85.0)])
    b.run(30, quality=BAD, HALL__A_CAT=0.0)
    assert b.state(HOT) == "unacked"
