"""The generator's printed rows, read back perfectly, must reconcile. Damaged ones must not."""

import copy
import random

import pytest

from bills.generate import LAYOUTS, compose, show, spoil
from claim_reconciler.models import COUNTED, ReadPage, ReadRow
from claim_reconciler.reconcile import reconcile
from evals.score import score_bill


def perfect_read(b):
    """What a flawless reader would return for these pages."""
    neg, pages = b.layout["neg"], []
    split_first = {(r["pages"][0], r["pos"]) for r in b.answer if len(r["pages"]) == 2}
    split_next = {r["pages"][1] for r in b.answer if len(r["pages"]) == 2}
    for n, rows in enumerate(b.pages, 1):
        out = []
        for pos, r in enumerate(rows, 1):
            x = "bottom" if (n, pos) in split_first else "top" if n in split_next and pos == 2 else None
            out.append(ReadRow(t=r["kind"], d=r["d"], q=r.get("q"), x=x,
                               u=None if r.get("u") is None else show(r["u"], neg),
                               a=None if r.get("a") is None else show(r["a"], neg)))  # fmt: skip
        pages.append(ReadPage(page=n, rows=out))
    return pages


def answer_for(b, expected="accept"):
    return dict(bill="t", pages=len(b.pages), expected=expected, rows=b.answer)


CASES = [(seed, layout, pages) for seed in range(12) for layout in LAYOUTS for pages in (5, 20, 50)]


@pytest.mark.parametrize("seed,layout,pages", CASES)
def test_generated_bills(seed, layout, pages):
    rng = random.Random(seed)
    b, total = compose(rng, layout, pages)
    assert len(b.pages) == pages
    read = perfect_read(b)
    v = reconcile(read)
    assert v.outcome == "accept", v.reason
    assert v.computed_cents == total
    s = score_bill(v, answer_for(b))
    assert s["exact"] and s["rows_added"] == 0, (s["missing"], s["extra"])

    # Drop, duplicate or alter one row: each must be caught.
    spots = [(p, i) for p, pg in enumerate(read) for i, r in enumerate(pg.rows) if r.t in COUNTED and not r.x]
    for damage in ("drop", "repeat", "alter"):
        p, i = rng.choice(spots)
        broken = copy.deepcopy(read)
        if damage == "drop":
            del broken[p].rows[i]
        elif damage == "repeat":
            broken[p].rows.insert(i, broken[p].rows[i].model_copy())
        else:
            broken[p].rows[i].a = "1.01"
        v = reconcile(broken)
        assert v.outcome == "review", damage
        assert p + 1 in {n for problem in v.problems for n in problem.pages}, damage

    spoil(b, rng)
    v = reconcile(perfect_read(b))
    assert v.outcome == "review"
    assert not score_bill(v, answer_for(b, "review"))["wrong_accept"]


def test_traps_are_present():
    kinds, splits, twins = set(), 0, 0
    for seed in range(12):
        b, _ = compose(random.Random(seed), "A", 20)
        kinds |= {r["kind"] for p in b.pages for r in p}
        splits += sum(len(r["pages"]) == 2 for r in b.answer)
        twins += sum(
            {**x, "pos": 0, "pages": 0} == {**y, "pos": 0, "pages": 0} for x, y in zip(b.answer, b.answer[1:], strict=False)
        )
    assert {"carried", "summary", "refund", "discount", "tax", "subtotal"} <= kinds
    assert splits > 5 and twins > 5
