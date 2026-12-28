import json
import random

import pytest
from fastapi.testclient import TestClient

from claim_reconciler.payments.contracts import Contracts
from claim_reconciler.payments.models import FindingKind
from evals.payments import ROOT, key
from web.app import app
from web.export_payments import CLAIM, PAYMENT
from web.payments import DATA, books

client = TestClient(app)
START = {"paid": "450", "adjustment": "450", "rate": "700"}


def check(**change) -> dict:
    r = client.post("/api/payments/DEMO150/check", json=START | change)
    assert r.status_code == 200, r.text
    return r.json()


def test_demo_data_is_the_development_set_plus_the_150_case():
    dev = ROOT / "claims/dev"
    for ours, theirs in (("sent", "claims"), ("received", "payments")):
        a = {p.name: p.read_bytes() for p in (DATA / ours).iterdir() if not p.name.startswith("demo")}
        assert a == {p.name: p.read_bytes() for p in (dev / theirs).iterdir()}
    assert (DATA / "sent/demo-150.837").read_text(encoding="utf-8") == CLAIM
    assert (DATA / "received/demo-150.835").read_text(encoding="utf-8") == PAYMENT
    ours, theirs = Contracts.load(DATA / "contracts.json").rates, Contracts.load(dev / "contracts.json").rates
    assert {k: v for k, v in ours.items() if k[1] != "X7001"} == theirs


def test_demo_findings_are_still_the_expected_ones():
    expected = json.loads((ROOT / "claims/dev/answers.json").read_text(encoding="utf-8"))["findings"]
    expected.append(dict(kind="underpaid", claim="DEMO150", line="1", amount=15000))
    assert sorted(map(str, map(key, expected))) == sorted(str(key(f.model_dump())) for f in books().report.findings)


def test_every_finding_can_be_opened():
    s = client.get("/api/payments").json()
    assert set(s["kinds"]) == set(FindingKind.__args__)  # the demo shows every kind
    for k in {f["key"] for f in s["findings"]}:
        r = client.get(f"/api/payments/{k}")
        assert r.status_code == 200, k
        d = r.json()
        assert d["findings"] and d["evidence"] and all(e["segments"] for e in d["evidence"]), k
        assert d["is_file"] or d["claims"] or d["payments"], k


def test_the_150_case():
    s = client.get("/api/payments").json()
    d = client.get(f"/api/payments/{s['opens_on']}").json()
    [f] = d["findings"]
    assert (f["kind"], f["amount"], f["expected"], f["actual"]) == ("underpaid", "$150.00", "$700.00", "$550.00")
    assert d["balances"] is True
    used = [x["text"] for e in d["evidence"] for x in e["segments"] if x["used"]]
    assert "SV1*HC:X7001*1000*UN*1***1~" in used and "CAS*CO*45*450~" in used


def test_lower_it_hide_it_and_still_get_caught():
    lowered = check(paid="400")
    assert (lowered["balances"], lowered["findings"][0]["kind"]) == (False, "not_balanced")
    assert (lowered["edit"]["gap"], lowered["edit"]["adjustment_to_fit"]) == ("$50.00", "500.00")
    hidden = check(paid="400", adjustment=lowered["edit"]["adjustment_to_fit"])
    [f] = hidden["findings"]
    assert (hidden["balances"], f["kind"], f["amount"]) == (True, "underpaid", "$200.00")
    changed = [x["text"] for e in hidden["evidence"] for x in e["segments"] if x["changed"]]
    assert changed == ["CLP*DEMO150*1*1000*400.00*100*12*MERDEMO150~", "SVC*HC:X7001*1000*400.00**1~", "CAS*CO*45*500.00~"]


def test_other_changes():
    assert check(paid="600", adjustment="300")["findings"][0]["kind"] == "paid_as_agreed"
    assert check(rate="550")["findings"][0]["kind"] == "paid_as_agreed"
    assert check(rate="500")["findings"][0]["kind"] == "overpaid"
    assert check(paid="$1,450")["edit"]["adjustment_to_fit"] is None  # no adjustment can hide this


def test_random_changes_agree_with_separate_arithmetic():
    """Charge 1,000 and patient share 100 are fixed. The answer is worked out here without the engine."""
    rng = random.Random(1)
    for _ in range(200):
        paid, cut, rate = (rng.choice([0, 45000, 60000, 90000, rng.randrange(100000)]) for _ in range(3))
        if rng.random() < 0.6:
            cut = max(0, 90000 - paid)
        d = check(paid=f"{paid / 100:.2f}", adjustment=f"{cut / 100:.2f}", rate=f"{rate / 100:.2f}")
        [f] = d["findings"]
        off = min(rate, 100000) - (paid + 10000)
        expected = "underpaid" if off > 0 else "overpaid" if off < 0 else "paid_as_agreed"
        if paid + cut != 90000:
            expected = "not_balanced"
        assert f["kind"] == expected, (paid, cut, rate)
        if expected != "not_balanced":
            assert f["amount"] == f"${abs(off) / 100:,.2f}"


def test_changes_do_not_stick():
    before = client.get("/api/payments/DEMO150").json()
    check(paid="1")
    assert client.get("/api/payments/DEMO150").json() == before
    assert check()["findings"] == before["findings"]


def test_every_claim_that_can_be_changed_starts_from_the_same_verdict():
    n = 0
    for k in {c.number for c in books().claims}:
        d = client.get(f"/api/payments/{k}").json()
        if d["edit"]:
            n += 1
            same = client.post(f"/api/payments/{k}/check", json={x: d["edit"][x] for x in START}).json()
            assert same["findings"] == d["findings"], k
    assert n > 20


@pytest.mark.parametrize("value", ["", "abc", "-5", "1.234", "1e3", "99999999", "٣", "4*5~"])
def test_bad_amounts(value):
    assert client.post("/api/payments/DEMO150/check", json=START | {"paid": value}).status_code == 422


def test_bad_requests():
    assert client.get("/api/payments/nope").status_code == 404
    assert client.post("/api/payments/nope/check", json=START).status_code == 404
    assert client.post("/api/payments/NOTOURS1/check", json=START).status_code == 422
    assert client.post("/api/payments/DEMO150/check", json={"paid": "1" * 50}).status_code == 422
