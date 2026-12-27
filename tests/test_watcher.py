"""The watcher's decisions, tested without a model."""

from pathlib import Path

import pytest

from claim_reconciler.reader import READ
from claim_reconciler.watcher import Live, Record, judge, luck

ROOT = Path(__file__).parent.parent


def rec(version, bill, review=False, reread=False, tokens=5000):
    return Record(time="t", bill=bill, version=version, review=review, reread=reread or review,
                  tokens_per_page=tokens, reason="off by $1.00" if review else "ok", pdf=f"{bill}.pdf")  # fmt: skip


def make(tmp_path, behaviour):
    """behaviour(version, bill) -> keyword arguments of rec"""
    versions = tmp_path / "versions"
    versions.mkdir()
    (versions / "v1.txt").write_text("keep\nold line\n")
    (versions / "v2.txt").write_text("keep\nnew line\n")
    calls = []

    def process(pdf, version, instructions, runs):
        calls.append((version, pdf.stem))
        return rec(version, pdf.stem, **behaviour(version, pdf.stem))

    live = Live(tmp_path / "ops", versions, tmp_path / "runs", process, lambda change, reasons, steps: change)
    return live, calls


def feed(live, names):
    return [live.handle(Path(f"{n}.pdf"))[1] for n in names]


def test_live_prompt_is_the_tested_prompt():
    assert (ROOT / "versions" / "v1.txt").read_text(encoding="utf-8") == READ


def test_luck_by_hand():
    # 8 old bills with 1 bad, 3 new bills all bad: C(4,3) * C(7,0) / C(11,3) = 4 / 165
    assert luck(3, 3, 1, 8) == pytest.approx(4 / 165)
    assert luck(0, 3, 1, 8) == pytest.approx(1)


def test_bad_version_is_rolled_back_and_blocked(tmp_path):
    live, calls = make(tmp_path, lambda v, b: {"review": v == "v2"})
    assert not any(feed(live, [f"a{i}" for i in range(8)]))
    live.release("v2")
    results = feed(live, ["b1", "b2", "b3"])
    assert results[:2] == [None, None]
    incident = results[2]
    assert incident["rolled_back"] and incident["bills"] == ["b1", "b2", "b3"]
    assert incident["likely_cause"] == "-old line\n+new line"
    assert calls[-3:] == [("v1", "b1"), ("v1", "b2"), ("v1", "b3")]
    assert live.state["active"] == "v1"
    with pytest.raises(SystemExit):
        live.release("v2")
    # The decision survives a restart.
    assert Live(live.ops, live.versions, live.runs, live.process, live.explain).state["active"] == "v1"


def test_bad_bills_do_not_cause_a_rollback(tmp_path):
    live, _ = make(tmp_path, lambda v, b: {"review": b.startswith("bad")})
    feed(live, [f"a{i}" for i in range(8)])
    live.release("v2")
    results = feed(live, ["bad1", "bad2", "bad3", "bad4", "bad5"])
    assert results[2] is not None and not results[2]["rolled_back"]
    assert live.state["active"] == "v2"
    assert results[3] is None and results[4] is None  # the alert is not repeated straight away


def test_one_bad_bill_is_not_enough(tmp_path):
    live, _ = make(tmp_path, lambda v, b: {"review": b == "b2"})
    feed(live, [f"a{i}" for i in range(8)])
    live.release("v2")
    assert not any(feed(live, [f"b{i}" for i in range(8)]))


def test_cost_rise_is_caught(tmp_path):
    live, _ = make(tmp_path, lambda v, b: {"tokens": 9000 if v == "v2" else 5000})
    feed(live, [f"a{i}" for i in range(6)])
    live.release("v2")
    assert feed(live, ["b1", "b2", "b3"])[2]["rolled_back"]


def test_too_few_bills_to_judge():
    assert judge([rec("v2", "x", review=True)] * 2, [rec("v1", "y")] * 20) is None
    assert judge([rec("v2", "x", review=True)] * 5, [rec("v1", "y")] * 4) is None
