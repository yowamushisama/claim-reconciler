"""Scores every finished run of a set and prints the results table.

python -m evals.report dev
"""

import argparse
import json
from pathlib import Path

from claim_reconciler.models import Verdict
from evals.score import score_bill, summarise

ROOT = Path(__file__).parent.parent


def load(kind: str, answer_file: Path) -> tuple[Verdict | None, list[dict]] | None:
    """None if this bill was never attempted."""
    out = ROOT / "runs" / kind / answer_file.stem
    if not out.exists():
        return None
    calls = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((out / "steps").glob("*.json"))]
    verdict = out / "verdict.json"
    return (Verdict.model_validate_json(verdict.read_text(encoding="utf-8")) if verdict.exists() else None), calls


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("set")
    ap.add_argument("--save", action="store_true")
    args = ap.parse_args()
    report = {}
    for kind in ("baseline", "pipeline"):
        scores, calls = [], []
        for f in sorted((ROOT / "bills" / args.set).glob(f"{args.set}-*.json")):
            loaded = load(kind, f)
            if loaded is None:
                continue
            answer = json.loads(f.read_text(encoding="utf-8"))
            s = score_bill(loaded[0], answer) | {"calls": len(loaded[1])}
            scores.append(s)
            calls += loaded[1]
            mark = "exact" if s["exact"] else "WRONG ACCEPT" if s["wrong_accept"] else (
                "accept" if s["accepted"] else "review" if s["finished"] else "DID NOT FINISH")  # fmt: skip
            print(f"{kind:9} {s['bill']:12} good={s['good']!s:5} {mark:14} rows {s['rows_found']}/{s['rows_total']}"
                  f" +{s['rows_added']}  {s['reason'][:110]}")  # fmt: skip
        if not scores:
            continue
        pages = sum(s["pages"] for s in scores)
        total = summarise(scores) | {
            "tokens_per_100_pages": round(sum(c["input_tokens"] + c["output_tokens"] for c in calls) * 100 / pages),
            "model_seconds_per_100_pages": round(sum(c["seconds"] for c in calls) * 100 / pages),
            "list_price_usd_per_100_pages": round(sum(c["list_price_usd"] for c in calls) * 100 / pages, 3),
        }
        report[kind] = {"summary": total, "bills": scores}
        print(json.dumps(total, indent=1))
    if args.save:
        out = ROOT / "evals" / "results" / f"{args.set}.json"
        out.write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
