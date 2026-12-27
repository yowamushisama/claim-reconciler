"""Scores a verdict against an answer file. Never used by the pipeline itself."""

from collections import Counter

from claim_reconciler.models import COUNTED, Row, Verdict


def row_identity(r: Row) -> tuple:
    text = " ".join(r.description.lower().split())
    return (r.pages[0], r.type, text, r.qty, r.unit_cents, r.amount_cents)


def score_bill(verdict: Verdict | None, answer: dict) -> dict:
    """One bill. verdict is None when the run could not finish."""
    truth = Counter(row_identity(Row(**r)) for r in answer["rows"])
    good = answer["expected"] == "accept"
    if verdict is None:
        got: Counter = Counter()
    else:
        got = Counter(row_identity(r) for r in verdict.rows if r.type in COUNTED)
    found = sum((truth & got).values())
    added = sum((got - truth).values())
    rows_right = got == truth
    accepted = verdict is not None and verdict.outcome == "accept"
    return {
        "bill": answer["bill"], "pages": answer["pages"], "good": good, "finished": verdict is not None,
        "accepted": accepted, "rows_total": sum(truth.values()), "rows_found": found, "rows_added": added,
        "rows_right": rows_right, "exact": good and accepted and rows_right,
        "wrong_accept": accepted and not (rows_right and good),
        "reason": verdict.reason if verdict else "did not finish",
        "missing": [list(k) for k in (truth - got).elements()][:20],
        "extra": [list(k) for k in (got - truth).elements()][:20],
    }  # fmt: skip


def summarise(scores: list[dict]) -> dict:
    good = [s for s in scores if s["good"]]
    bad = [s for s in scores if not s["good"]]
    accepted = [s for s in scores if s["accepted"]]

    def of(n: int, d: int) -> str:
        return f"{n} of {d}"

    return {
        "rebuilt_exactly": of(sum(s["exact"] for s in good), len(good)),
        "wrong_total_sent_to_review": of(sum(s["finished"] and not s["accepted"] for s in bad), len(bad)),
        "accepted_with_a_wrong_row": of(sum(s["wrong_accept"] for s in accepted), len(accepted)),
        "good_bills_sent_to_review": of(sum(s["finished"] and not s["accepted"] for s in good), len(good)),
        "rows_found": of(sum(s["rows_found"] for s in scores), sum(s["rows_total"] for s in scores)),
        "rows_wrongly_added": sum(s["rows_added"] for s in scores),
        "did_not_finish": of(sum(not s["finished"] for s in scores), len(scores)),
    }
