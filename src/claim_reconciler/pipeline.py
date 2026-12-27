"""Runs one bill from PDF to Accept or Review.

    claim-reconciler bill.pdf              the pipeline
    claim-reconciler bill.pdf --baseline   one prompt with every page
Run the same command again after an interruption: finished calls are not repeated.
"""

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .claude_client import AllowanceUsedUp, FailedRead
from .models import ReadPage, Verdict
from .reader import page_images, read_lead, read_pages
from .reconcile import reconcile

CHUNK, WORKERS = 5, 3


def with_retry(call, *args):
    """A failed read is tried once more, as a new attempt."""
    try:
        return call(*args, 1)
    except FailedRead:
        return call(*args, 2)


def run_baseline(pdf: Path, steps: Path) -> Verdict:
    images = page_images(pdf)
    numbers = list(range(1, len(images) + 1))
    return reconcile(with_retry(read_pages, images, numbers, steps, "baseline"))


def run_pipeline(pdf: Path, steps: Path) -> Verdict:
    images = page_images(pdf)
    chunks = [list(range(i, min(i + CHUNK, len(images) + 1))) for i in range(1, len(images) + 1, CHUNK)]
    with ThreadPoolExecutor(WORKERS) as pool:
        lead_job = pool.submit(with_retry, read_lead, images, steps)
        jobs = [pool.submit(with_retry, read_pages, images, c, steps, f"read-{c[0]:03d}") for c in chunks]
        lead = lead_job.result()
        pages: dict[int, ReadPage] = {p.page: p for job in jobs for p in job.result()}

        first = reconcile(list(pages.values()), lead)
        if first.outcome == "accept":
            return first
        # Reread only the suspect pages. The reader is not told why.
        suspects = sorted({n for problem in first.problems for n in problem.pages if n in pages})
        groups = [suspects[i : i + CHUNK] for i in range(0, len(suspects), CHUNK)]
        rereads = [pool.submit(read_pages, images, g, steps, f"reread-{g[0]:03d}", 3) for g in groups]
        for job in rereads:
            try:
                pages.update({p.page: p for p in job.result()})
            except FailedRead:
                pass  # keep the first reading; the checks below decide
        return reconcile(list(pages.values()), lead)


def main() -> int:
    ap = argparse.ArgumentParser(description="Rebuild a hospital bill and check it to the cent.")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--baseline", action="store_true")
    ap.add_argument("--runs", type=Path, default=Path("runs"))
    args = ap.parse_args()
    out = args.runs / ("baseline" if args.baseline else "pipeline") / args.pdf.stem
    try:
        verdict = (run_baseline if args.baseline else run_pipeline)(args.pdf, out / "steps")
    except AllowanceUsedUp as e:
        print(e, file=sys.stderr)
        return 3
    except FailedRead as e:
        print(f"DID NOT FINISH: {e}", file=sys.stderr)
        return 2
    (out / "verdict.json").write_text(verdict.model_dump_json(indent=1), encoding="utf-8")
    calls = [json.loads(p.read_text(encoding="utf-8")) for p in (out / "steps").glob("*.json")]
    print(f"{verdict.outcome.upper()}: {verdict.reason}")
    print(f"{len(calls)} calls, {sum(c['input_tokens'] for c in calls):,} tokens in, "
          f"{sum(c['output_tokens'] for c in calls):,} out")  # fmt: skip
    return 0 if verdict.outcome == "accept" else 1


if __name__ == "__main__":
    raise SystemExit(main())
