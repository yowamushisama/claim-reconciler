"""Reading files: separators, broken envelopes, amounts, contracts and the command."""

import json
import sys
from pathlib import Path

import pytest

from claim_reconciler.payments import cli
from claim_reconciler.payments.contracts import Contracts, Rate
from claim_reconciler.payments.read_835 import read_payments
from claim_reconciler.payments.read_837 import read_claims
from claim_reconciler.payments.x12 import BadFile, Segment, transactions

FILES = Path(__file__).parent / "files"
CLAIM = (FILES / "claims/one.837").read_text(encoding="utf-8")
PAYMENT = (FILES / "payments/one.835").read_text(encoding="utf-8")


def test_reads_a_whole_claim():
    [c], unused = read_claims(CLAIM, "one.837")
    assert (c.number, c.charge, c.payer_id, c.patient, c.diagnoses) == ("C2", 100000, "MER", "ANN SAMPLE", ["Z000"])
    [x] = c.lines
    assert (x.no, x.ref, x.code, x.units, str(x.day)) == ("1", "C2-1", "X1001", 1, "2026-06-01")
    assert not unused


def test_other_separators_say_the_same_thing():
    changed = PAYMENT.replace("~\n", "\n").replace(":", ">").replace("*", "|")
    a, b = read_payments(PAYMENT, "x")[0], read_payments(changed, "x")[0]
    assert a == b


def test_unused_segments_are_reported():
    _, unused = read_payments(PAYMENT, "x")
    assert unused == {"N1*PE": 1}


@pytest.mark.parametrize(
    "old, new, message",
    [
        ("SE*13*", "SE*12*", "13 were found"),
        ("SE*13*0001", "SE*13*0002", "does not match"),
        ("IEA*1*000000002~", "", "before its IEA"),
        ("IEA*1*000000002~", "IEA*1*0000", "cut off"),
        ("CLP*C2*1*1000*450", "CLP*C2*1*1,000*450", "not an amount"),
        ("20260620~\nTRN", "20261320~\nTRN", "not a date"),
        ("TRN*1*T100", "TRN*1*", "TRN02 is missing"),
        ("ISA*00*  ", "ISA*00*", "standard length"),
        ("ST*835", "ST*277", "not supported"),
    ],
)
def test_broken_files_are_rejected_whole(old, new, message):
    assert PAYMENT.count(old) == 1
    with pytest.raises(BadFile, match=message):
        read_payments(PAYMENT.replace(old, new), "x")


def test_empty_and_wrong_files():
    with pytest.raises(BadFile):
        transactions("")
    with pytest.raises(BadFile):
        read_claims(PAYMENT, "x")


@pytest.mark.parametrize(
    "text, cents", [("1000", 100000), ("1000.5", 100050), ("-0.05", -5), (".5", 50), ("12.", 1200), ("0", 0)]
)
def test_amounts(text, cents):
    assert Segment(1, ("X", text), ":").cents(1) == cents


@pytest.mark.parametrize("text", ["1.234", "1,000", "abc", "-", ".", "1e3"])
def test_bad_amounts(text):
    with pytest.raises(BadFile):
        Segment(1, ("X", text), ":").cents(1)


def test_overlapping_rates_are_refused():
    a = Rate(payer_id="P", code="X", cents=1, start="2026-01-01", end="2026-06-30")
    with pytest.raises(ValueError, match="overlap"):
        Contracts([a, a.model_copy(update={"start": a.end})])


def command(monkeypatch, tmp_path, payments: Path) -> dict:
    out = tmp_path / "out.json"
    monkeypatch.setattr(sys, "argv", [
        "claim-payments", "--claims", str(FILES / "claims"), "--payments", str(payments),
        "--contracts", str(FILES / "rates.json"), "--as-of", "2026-07-20", "--out", str(out)])  # fmt: skip
    assert cli.main() == 0
    return json.loads(out.read_text(encoding="utf-8"))


def test_command(monkeypatch, tmp_path, capsys):
    report = command(monkeypatch, tmp_path, FILES / "payments")
    [f] = report["findings"]
    assert (f["kind"], f["amount"]) == ("underpaid", 15000)
    assert "underpaid" in capsys.readouterr().out


def test_command_reports_an_unreadable_file(monkeypatch, tmp_path):
    folder = tmp_path / "payments"
    folder.mkdir()
    (folder / "bad.835").write_text("not a payment", encoding="utf-8")
    report = command(monkeypatch, tmp_path, folder)
    assert [f["kind"] for f in report["findings"]] == ["unclear", "no_response"]
