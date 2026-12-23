"""What gets saved, and how gaps in the data come back out."""

from services.common.sample import BAD, GOOD, STALE, Sample
from services.site.history import Recorder, with_gaps


def rows(recorder: Recorder) -> list[tuple]:
    return [(ts.timestamp(), value, quality) for ts, _, value, quality in recorder.waiting]


def test_recorder_saves_each_reading_once_and_marks_gaps_without_a_value():
    r = Recorder()
    r.add({"X": Sample(1.0, GOOD, 100.0)})
    r.add({"X": Sample(1.0, GOOD, 100.0)})  # the same reading again
    r.add({"X": Sample(1.0, GOOD, 102.0)})  # same value, but measured again
    r.add({"X": Sample(1.0, STALE, 102.0)})
    r.add({"X": Sample(1.0, STALE, 102.0)})
    r.add({"X": Sample(None, BAD, 110.0)})
    r.add({"X": Sample(True, GOOD, 111.0)})
    assert rows(r) == [
        (100.0, 1.0, GOOD),
        (102.0, 1.0, GOOD),
        (107.0, None, STALE),
        (110.0, None, BAD),
        (111.0, 1.0, GOOD),
    ]


def test_gaps_break_the_line():
    gap = [None, None, None]
    # Lost and found inside one bucket
    assert with_gaps([(0, 1, 1, 1, False), (10, 2, 2, 2, True), (20, 3, 3, 3, False)], 10) == [
        [0, 1, 1, 1], [10, 2, 2, 2], [15, *gap], [20, 3, 3, 3],
    ]  # fmt: skip
    # Nobody recording at all: no rows, so the hole itself is the evidence
    assert with_gaps([(0, 1, 1, 1, False), (100, 2, 2, 2, False)], 10) == [
        [0, 1, 1, 1], [10, *gap], [100, 2, 2, 2],
    ]  # fmt: skip
    assert with_gaps([(0, None, None, None, True)], 10) == [[0, *gap]]


def test_a_reading_that_was_on_its_way_when_data_was_lost_comes_after_the_gap():
    r = Recorder()
    r.add({"X": Sample(None, BAD, 0.0)})  # nothing has ever arrived: no row
    r.add({"X": Sample(1.0, GOOD, 100.0)})
    r.add({"X": Sample(None, BAD, 100.0)})  # even with the very same timestamp
    r.add({"X": Sample(2.0, GOOD, 100.5)})
    assert rows(r) == [(100.0, 1.0, GOOD), (100.001, None, BAD), (100.5, 2.0, GOOD)]
