"""Scores the payment engine against a set's answers.

python -m evals.payments dev [--save]
"""

import argparse
import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path

from claim_reconciler.payments.cli import check_folders

ROOT = Path(__file__).parent.parent
FINE = {"paid_as_agreed", "waiting", "replaced"}  # nothing for a person to do


def key(f: dict) -> tuple:
    return f["kind"], f.get("claim") or f.get("file"), f.get("line"), f["amount"]


def score(found: list[dict], expected: list[dict]) -> dict:
    a, b = Counter(map(key, found)), Counter(map(key, expected))
    missing, extra = b - a, a - b
    problems = [k for k in b.elements() if k[0] not in FINE]
    right = [k for k in b.elements() if k[0] in FINE]
    accepted = {k[1:3] for k in a if k[0] in FINE}
    flagged = {k[1:3] for k in a if k[0] not in FINE}
    return {
        "expected_findings": b.total(),
        "problems_found_with_right_type_and_amount": f"{sum((a & Counter(problems)).values())} of {len(problems)}",
        "problems_accepted_as_correct": sum(k[1:3] in accepted for k in problems),
        "correct_items_wrongly_flagged": sum(k[1:3] in flagged for k in right),
        "missing": sorted(map(list, missing.elements()), key=str),
        "extra": sorted(map(list, extra.elements()), key=str),
        "by_kind": dict(sorted(Counter(k[0] for k in b.elements()).items())),
    }


def code_hash() -> str:
    """Identifies the engine that produced a result."""
    files = sorted((ROOT / "src/claim_reconciler/payments").glob("*.py")) + [ROOT / "src/claim_reconciler/models.py"]
    return hashlib.sha256(b"".join(f.read_bytes().replace(b"\r\n", b"\n") for f in files)).hexdigest()


def evaluate(folder: Path) -> dict:
    answers = json.loads((folder / "answers.json").read_text(encoding="utf-8"))
    report, _ = check_folders(
        folder / "claims", folder / "payments", folder / "contracts.json", date.fromisoformat(answers["as_of"])
    )
    m = report.money
    return score([f.model_dump() for f in report.findings], answers["findings"]) | {
        "money_cents": m.model_dump(),
        "every_cent_assigned": m.received == m.to_claims + m.to_unknown_claims - m.withheld + m.unexplained,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("set")
    ap.add_argument("--save", action="store_true")
    args = ap.parse_args()
    result = {"set": args.set, "engine_sha256": code_hash()} | evaluate(ROOT / "claims" / args.set)
    text = json.dumps(result, indent=1)
    print(text)
    if args.save:
        out = ROOT / "evals/results" / f"payments-{args.set}.json"
        out.write_text(text + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
