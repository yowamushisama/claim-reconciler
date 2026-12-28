"""The generated sets: files unchanged, and the engine still finds everything planted in them."""

import hashlib
import json
from pathlib import Path

import pytest

from claims.generate import SETS, make
from evals.payments import ROOT, evaluate, score

MADE = [s for s in SETS if (ROOT / "claims" / s).exists()]


@pytest.mark.parametrize("name", MADE)
def test_files_match_their_hashes(name):
    folder = ROOT / "claims" / name
    hashes = json.loads((folder / "HASHES.json").read_text(encoding="utf-8"))
    assert {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()} == {*hashes, "HASHES.json"}
    for file, expected in hashes.items():
        assert hashlib.sha256((folder / file).read_bytes()).hexdigest() == expected, file


def perfect(result: dict) -> bool:
    clean = not (result["missing"] or result["extra"])
    return clean and result["problems_accepted_as_correct"] == 0 and result["every_cent_assigned"]


def test_dev_set():
    assert perfect(evaluate(ROOT / "claims/dev"))


def test_a_fresh_set(tmp_path: Path):
    make(tmp_path / "new", 7, 200, SETS["dev"][2])
    result = evaluate(tmp_path / "new")
    assert perfect(result), (result["missing"], result["extra"])


def test_scorer_notices_mistakes():
    def f(kind, line, amount=0):
        return dict(kind=kind, claim="C1", line=line, amount=amount)

    expected = [f("underpaid", "1", 500), f("paid_as_agreed", "2"), f("underpaid", "3", 100)]
    found = [f("paid_as_agreed", "1"), f("denied", "2", 900), f("underpaid", "3", 99)]
    s = score(found, expected)
    assert s["problems_found_with_right_type_and_amount"] == "0 of 2"
    assert (s["problems_accepted_as_correct"], s["correct_items_wrongly_flagged"]) == (1, 1)
    assert (len(s["missing"]), len(s["extra"])) == (3, 3)
