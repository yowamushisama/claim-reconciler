"""Watches the live version and rolls back a bad one.

    python -m claim_reconciler.watcher run bills/live/*.pdf     process bills with the live version
    python -m claim_reconciler.watcher release v2               make a version live
    python -m claim_reconciler.watcher status

A version is one file of reader instructions in versions/. Plain rules decide what happens. The model is only
asked to suggest a likely cause, after the decision is made.

The watcher sees what production sees: verdicts, rereads and tokens. It has no answer files, so it cannot notice
a mistake that still adds up.
"""

import argparse
import difflib
import json
from collections.abc import Callable
from datetime import datetime
from math import comb
from pathlib import Path
from statistics import median

from pydantic import BaseModel, ConfigDict

from .claude_client import AllowanceUsedUp, FailedRead, ask
from .pipeline import run_bill

MIN_NEW, MIN_OLD, WINDOW = 3, 5, 20  # bills needed on each side before judging, and how far back to look
CHANCE = 0.05  # act only if a rise this large would happen by luck less often than this
COST_RISE = 1.5
CONFIRM = 3  # failed bills to rerun on the previous version


class Record(BaseModel):
    """What is known about one processed bill, without any answer file."""

    time: str
    bill: str
    version: str
    review: bool
    reread: bool
    tokens_per_page: int
    reason: str
    pdf: str


class Signal(BaseModel):
    metric: str  # review, reread or cost
    summary: str


def luck(bad_new: int, n_new: int, bad_old: int, n_old: int) -> float:
    """Chance of at least this many bad bills on the new side if both versions were equally good (Fisher)."""
    bad, total = bad_new + bad_old, n_new + n_old
    ways = sum(comb(bad, k) * comb(total - bad, n_new - k) for k in range(bad_new, min(bad, n_new) + 1))
    return ways / comb(total, n_new)


def judge(new: list[Record], old: list[Record]) -> Signal | None:
    """The strongest reason to doubt the new version, or None."""
    if len(new) < MIN_NEW or len(old) < MIN_OLD:
        return None
    for metric, words in (("review", "sent to review"), ("reread", "needing a reread")):
        a, b = sum(getattr(r, metric) for r in new), sum(getattr(r, metric) for r in old)
        if a / len(new) > b / len(old) and luck(a, len(new), b, len(old)) < CHANCE:
            return Signal(
                metric=metric, summary=f"Bills {words} rose from {b} of {len(old)} to {a} of {len(new)}."
            )
    a, b = median(r.tokens_per_page for r in new), median(r.tokens_per_page for r in old)
    if a > b * COST_RISE:
        return Signal(metric="cost", summary=f"Tokens per page rose from {b:,.0f} to {a:,.0f}.")
    return None


def is_better(old: Record, new: Record, metric: str) -> bool:
    if metric == "cost":
        return new.tokens_per_page > old.tokens_per_page * COST_RISE
    return getattr(new, metric) and not getattr(old, metric)


class Cause(BaseModel):
    model_config = ConfigDict(extra="forbid")
    likely_cause: str


def explain(change: str, reasons: list[str], steps: Path) -> str:
    prompt = (
        "Instructions for an AI that copies lines from hospital bills were changed, and results got worse.\n"
        f"Change (- old, + new):\n{change}\n\nWhat the checks reported afterwards:\n" + "\n".join(reasons) + "\n\n"
        "In one or two plain sentences, give the most likely cause. Use only what is shown here."
    )
    try:
        return ask(Cause, "You explain software incidents briefly and plainly.", prompt, [], steps, "cause").likely_cause
    except FailedRead:
        return "No explanation is available."


def process(pdf: Path, version: str, instructions: str, runs: Path) -> Record:
    """Run one bill with one version and note what production could know about it."""
    out = runs / version
    try:
        verdict = run_bill(pdf, False, out, instructions)
        review, reason = verdict.outcome == "review", verdict.reason
    except FailedRead as e:
        review, reason = True, f"The bill could not be read: {e}"
    calls = [json.loads(p.read_text(encoding="utf-8")) for p in (out / "pipeline" / pdf.stem / "steps").glob("*.json")]
    pages = max((c["images"] for c in calls if c["name"] == "lead"), default=1)
    return Record(
        time=datetime.now().isoformat(timespec="seconds"), bill=pdf.stem, version=version, review=review,
        reread=any(c["name"].startswith("reread") for c in calls), reason=reason, pdf=pdf.as_posix(),
        tokens_per_page=round(sum(c["input_tokens"] + c["output_tokens"] for c in calls) / pages),
    )  # fmt: skip


class Live:
    """The live version, its log, and the watcher. State is kept in plain files under `ops`."""

    def __init__(self, ops: Path, versions: Path, runs: Path, process: Callable = process, explain: Callable = explain):
        self.ops, self.versions, self.runs = ops, versions, runs
        self.process, self.explain = process, explain
        ops.mkdir(parents=True, exist_ok=True)
        self.state_file, self.log_file = ops / "live.json", ops / "log.jsonl"
        if not self.state_file.exists():
            self._save({"active": "v1", "previous": None, "blocked": [], "judge_after": 0, "events": []})
        self.state = json.loads(self.state_file.read_text(encoding="utf-8"))

    def _save(self, state: dict) -> None:
        part = self.state_file.with_suffix(".part")
        part.write_text(json.dumps(state, indent=1) + "\n", encoding="utf-8", newline="\n")
        part.replace(self.state_file)

    def _event(self, kind: str, version: str) -> None:
        self.state["events"].append({"kind": kind, "version": version, "after_bills": len(self.log())})

    def text(self, version: str) -> str:
        return (self.versions / f"{version}.txt").read_text(encoding="utf-8")

    def log(self) -> list[Record]:
        if not self.log_file.exists():
            return []
        return [Record.model_validate_json(x) for x in self.log_file.read_text(encoding="utf-8").splitlines()]

    def release(self, version: str) -> None:
        self.text(version)  # must exist
        if version in self.state["blocked"]:
            raise SystemExit(f"{version} was rolled back. Release the fix as a new version.")
        if version == self.state["active"]:
            raise SystemExit(f"{version} is already live.")
        self.state |= {"previous": self.state["active"], "active": version, "judge_after": 0}
        self._event("release", version)
        self._save(self.state)

    def handle(self, pdf: Path) -> tuple[Record, dict | None]:
        """Process one incoming bill, then look at how the live version is doing."""
        version = self.state["active"]
        record = self.process(pdf, version, self.text(version), self.runs)
        with self.log_file.open("a", encoding="utf-8", newline="\n") as f:
            f.write(record.model_dump_json() + "\n")
        return record, self.watch()

    def watch(self) -> dict | None:
        active, previous = self.state["active"], self.state["previous"]
        log = self.log()
        if previous is None or len(log) < self.state["judge_after"]:
            return None
        new = [r for r in log if r.version == active][-WINDOW:]
        old = [r for r in log if r.version == previous][-WINDOW:]
        signal = judge(new, old)
        if signal is None:
            return None

        # Is it the version or the bills? Run the same bills on the previous version.
        suspects = [r for r in new if signal.metric == "cost" or getattr(r, signal.metric)][-CONFIRM:]
        again = [self.process(Path(r.pdf), previous, self.text(previous), self.runs) for r in suspects]
        fixed = sum(is_better(o, n, signal.metric) for o, n in zip(again, suspects, strict=True))
        guilty = fixed * 2 > len(suspects)
        change = "\n".join(
            x for x in difflib.unified_diff(
                self.text(previous).splitlines(), self.text(active).splitlines(), lineterm="", n=0)
            if not x.startswith(("---", "+++", "@@"))
        )  # fmt: skip
        reasons = [r.reason for r in suspects]
        incident = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "version": active,
            "previous": previous,
            "what_changed": signal.summary,
            "since": f"{active} went live, {len(new)} bills ago",
            "bills": [r.bill for r in suspects],
            "check": f"The same {len(suspects)} bills were run again on {previous}: {fixed} came out better.",
            "likely_cause": self.explain(change, reasons, self.runs / "causes") if guilty
            else "The previous version has the same trouble with these bills, so the bills are the likelier cause.",
            "action": f"Rolled back to {previous}. {active} is blocked." if guilty
            else f"Kept {active} live. A person should look at these bills.",
            "rolled_back": guilty,
            "instruction_change": change,
            "reasons": reasons,
        }  # fmt: skip
        if guilty:
            self.state["blocked"].append(active)
            self.state |= {"active": previous, "previous": None}
        else:
            self.state["judge_after"] = len(log) + MIN_NEW  # do not repeat the same alert after every bill
        self._event("rollback" if guilty else "alert", active)
        self._save(self.state)
        name = f"incident-{len(list(self.ops.glob('incident-*.json'))) + 1:02d}.json"
        (self.ops / name).write_text(json.dumps(incident, indent=1) + "\n", encoding="utf-8", newline="\n")
        return incident


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["run", "release", "status"])
    ap.add_argument("what", nargs="*")
    ap.add_argument("--ops", type=Path, default=Path("ops"))
    args = ap.parse_args()
    live = Live(args.ops, Path("versions"), Path("runs/live"))
    if args.command == "release":
        live.release(args.what[0])
    for pdf in args.what if args.command == "run" else []:
        try:
            r, incident = live.handle(Path(pdf))
        except AllowanceUsedUp as e:
            print(f"STOPPED: {e}")
            return 3
        result = ("REVIEW" if r.review else "ACCEPT") + (" after a reread" if r.reread else "")
        print(f"{r.version}  {r.bill}  {result}", flush=True)
        if incident:
            for key in ("what_changed", "since", "bills", "check", "likely_cause", "action"):
                print(f"    {key.replace('_', ' ')}: {incident[key]}", flush=True)
    print(f"Live version: {live.state['active']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
