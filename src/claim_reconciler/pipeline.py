"""Runs one bill from PDF to Accept or Review.

    claim-reconciler bill.pdf              the pipeline
    claim-reconciler bill.pdf --baseline   one prompt with every page
Run the same command again after an interruption: finished calls are not repeated.
"""

import argparse
import json
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from .claude_client import AllowanceUsedUp, FailedRead
from .models import LeadReport, ReadPage, Verdict
from .reader import READ, page_images, read_lead, read_pages
from .reconcile import reconcile

CHUNK, WORKERS = 5, 3
REREAD_DPI = 200
Result = tuple[Verdict, list[ReadPage], LeadReport | None]


def with_retry(call, *args):
    """A failed read is tried once more, as a new attempt."""
    try:
        return call(*args, 1)
    except FailedRead:
        return call(*args, 2)


def run_baseline(pdf: Path, steps: Path) -> Result:
    images = page_images(pdf)
    numbers = list(range(1, len(images) + 1))
    pages = with_retry(read_pages, images, numbers, steps, "baseline")
    return reconcile(pages), pages, None


def reread_groups(suspects: set[int], pages: dict[int, ReadPage]) -> list[list[int]]:
    """One page per call, except that pages sharing a split row stay together so both halves are seen."""
    linked = {n for n, p in pages.items() if n + 1 in pages and (
        any(r.x == "bottom" for r in p.rows) or any(r.x == "top" for r in pages[n + 1].rows))}  # fmt: skip
    wanted = suspects | {n + 1 for n in suspects & linked} | {n for n in linked if n + 1 in suspects}
    groups: list[list[int]] = []
    for n in sorted(wanted):
        if groups and groups[-1][-1] == n - 1 and n - 1 in linked and len(groups[-1]) < CHUNK:
            groups[-1].append(n)
        else:
            groups.append([n])
    return groups


def run_pipeline(pdf: Path, steps: Path, instructions: str = READ) -> Result:
    images = page_images(pdf)
    read = partial(read_pages, instructions=instructions)
    chunks = [list(range(i, min(i + CHUNK, len(images) + 1))) for i in range(1, len(images) + 1, CHUNK)]
    with ThreadPoolExecutor(WORKERS) as pool:
        lead_job = pool.submit(with_retry, read_lead, images, steps)
        jobs = [pool.submit(with_retry, read, images, c, steps, f"read-{c[0]:03d}") for c in chunks]
        lead = lead_job.result()
        pages: dict[int, ReadPage] = {p.page: p for job in jobs for p in job.result()}

        first = reconcile(list(pages.values()), lead)
        if first.outcome == "accept":
            return first, list(pages.values()), lead
        # Reread only the suspect pages, larger and on their own. The reader is not told why.
        suspects = {n for problem in first.problems for n in problem.pages if n in pages}
        sharp = page_images(pdf, REREAD_DPI)
        groups = reread_groups(suspects, pages)
        rereads = [pool.submit(read, sharp, g, steps, f"reread-{g[0]:03d}", 3) for g in groups]
        for job in rereads:
            try:
                pages.update({p.page: p for p in job.result()})
            except FailedRead:
                pass  # keep the first reading; the checks below decide
        return reconcile(list(pages.values()), lead), list(pages.values()), lead


def run_bill(pdf: Path, baseline: bool, runs: Path, instructions: str = READ) -> Verdict:
    """Run one bill and save the verdict with the readings it was based on."""
    out = runs / ("baseline" if baseline else "pipeline") / pdf.stem
    out.mkdir(parents=True, exist_ok=True)
    if baseline:
        verdict, pages, lead = run_baseline(pdf, out / "steps")
    else:
        verdict, pages, lead = run_pipeline(pdf, out / "steps", instructions)
    reading = {"pages": [p.model_dump(exclude_defaults=True) for p in pages], "lead": lead and lead.model_dump()}
    (out / "reading.json").write_text(json.dumps(reading), encoding="utf-8")
    (out / "verdict.json").write_text(verdict.model_dump_json(indent=1), encoding="utf-8")
    return verdict


def main() -> int:
    ap = argparse.ArgumentParser(description="Rebuild a hospital bill and check it to the cent.")
    ap.add_argument("pdf", type=Path, nargs="+")
    ap.add_argument("--baseline", action="store_true")
    ap.add_argument("--runs", type=Path, default=Path("runs"))
    args = ap.parse_args()
    worst = 0
    for pdf in args.pdf:
        try:
            verdict = run_bill(pdf, args.baseline, args.runs)
            line, code = f"{verdict.outcome.upper()}: {verdict.reason}", 0 if verdict.outcome == "accept" else 1
        except AllowanceUsedUp as e:
            print(f"{pdf.stem}  STOPPED: {e}", file=sys.stderr, flush=True)
            return 3
        except FailedRead as e:
            line, code = f"DID NOT FINISH: {e}", 2
        except Exception:
            line, code = f"DID NOT FINISH: {traceback.format_exc()}", 2
        print(f"{pdf.stem}  {line}", flush=True)
        worst = max(worst, code)
    return worst


if __name__ == "__main__":
    raise SystemExit(main())
