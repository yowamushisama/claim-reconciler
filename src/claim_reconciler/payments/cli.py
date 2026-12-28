"""Checks a folder of claims against a folder of payments.

claim-payments --claims DIR --payments DIR --contracts FILE --as-of 2026-12-01 [--out FILE]
"""

import argparse
import json
from collections import Counter
from collections.abc import Callable
from datetime import date
from pathlib import Path

from ..models import money
from .check import Report, run
from .contracts import Contracts
from .models import Finding
from .read_835 import read_payments
from .read_837 import read_claims
from .x12 import BadFile


def read_folder(folder: Path, pattern: str, read: Callable) -> tuple[list, dict[str, dict[str, int]], list[Finding]]:
    items, unused, rejected = [], {}, []
    for path in sorted(folder.glob(pattern)):
        try:
            found, skipped = read(path.read_bytes().decode("utf-8"), path.name)
        except (BadFile, UnicodeDecodeError) as e:
            reason = f"The file could not be read, so none of it was used: {e}."
            rejected.append(Finding(kind="unclear", file=path.name, reason=reason))
            continue
        items += found
        if skipped:
            unused[path.name] = dict(sorted(skipped.items()))
    return items, unused, rejected


def check_folders(claims: Path, payments: Path, contracts: Path, as_of: date) -> tuple[Report, dict]:
    """The report, and the segments in each file that were not used."""
    sent, unused_837, bad_837 = read_folder(claims, "*.837", read_claims)
    paid, unused_835, bad_835 = read_folder(payments, "*.835", read_payments)
    report = run(sent, paid, Contracts.load(contracts), as_of)
    report.findings = bad_837 + bad_835 + report.findings
    return report, unused_837 | unused_835


def main() -> int:
    ap = argparse.ArgumentParser(prog="claim-payments")
    ap.add_argument("--claims", type=Path, required=True)
    ap.add_argument("--payments", type=Path, required=True)
    ap.add_argument("--contracts", type=Path, required=True)
    ap.add_argument("--as-of", type=date.fromisoformat, required=True)
    ap.add_argument("--out", type=Path, help="write every finding here as JSON")
    args = ap.parse_args()
    for folder in (args.claims, args.payments):
        if not folder.is_dir():
            ap.error(f"{folder} is not a folder")
    report, unused = check_folders(args.claims, args.payments, args.contracts, args.as_of)
    if args.out:
        body = report.model_dump(mode="json", exclude_none=True) | {"unused_segments": unused}
        args.out.write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8", newline="\n")
    counts, amounts = Counter(), Counter()
    for f in report.findings:
        counts[f.kind] += 1
        amounts[f.kind] += f.amount
    for kind, n in counts.most_common():
        print(f"{kind:<16}{n:>6}{money(amounts[kind]):>16}")
    skipped = Counter()
    for found in unused.values():
        skipped.update(found)
    if skipped:
        print("Segments not used: " + ", ".join(f"{k} x{n}" for k, n in sorted(skipped.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
