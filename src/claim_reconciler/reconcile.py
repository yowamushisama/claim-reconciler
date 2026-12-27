"""The reconciler: plain code, no model. It never changes a row to make a sum work."""

import re

from .models import COUNTED, LeadReport, Problem, ReadPage, ReadRow, Row, Verdict, money, parse_cents

NEGATIVE = {"refund", "discount"}
# When several checks fail, the reason shown first is the one closest to the cause.
ORDER = [
    "unreadable", "split", "row_math", "sign", "carried", "section_total", "missing_total",
    "summary", "grand_total", "lead",
]  # fmt: skip


def section_key(name: str) -> str:
    name = re.sub(r"\(?\b(continued|cont'd|cont\.?)(?!\w)\)?", " ", name, flags=re.I)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", name.lower()).split())


def _join_splits(pages: list[ReadPage]) -> tuple[list[tuple[list[int], int, ReadRow]], list[Problem]]:
    """Flatten pages into rows, merging each 'bottom' half with the 'top' half on the next page."""
    flat: list[tuple[list[int], int, ReadRow]] = []
    problems: list[Problem] = []
    pending: int | None = None  # index in flat of a 'bottom' half waiting for its other half

    def unclear(on: list[int]) -> None:
        text = f"Page {on[0]}: a row is split across the page break and its other half is unclear."
        problems.append(Problem(kind="split", pages=on, reason=text))

    for page in pages:
        for pos, r in enumerate(page.rows, 1):
            if r.x == "top":
                if pending is None or flat[pending][0] != [page.page - 1]:
                    unclear([page.page - 1, page.page] if page.page > 1 else [page.page])
                    flat.append(([page.page], pos, r))
                    continue
                on, first_pos, top = flat[pending]
                clash = any(getattr(top, k) is not None and getattr(r, k) is not None for k in "qua")
                if clash or top.t != r.t or not top.d or not r.d:
                    unclear([*on, page.page])
                merged = ReadRow(
                    t=top.t, d=f"{top.d} {r.d}".strip(), n=top.n or r.n,
                    q=top.q if top.q is not None else r.q, u=top.u or r.u, a=top.a or r.a,
                )  # fmt: skip
                flat[pending] = ([*on, page.page], first_pos, merged)
                pending = None
                continue
            if pending is not None and r.t not in ("section", "carried"):
                unclear([*flat[pending][0], page.page])
                pending = None
            flat.append(([page.page], pos, r))
            if r.x == "bottom":
                pending = len(flat) - 1
    if pending is not None:
        unclear(flat[pending][0])
    return flat, problems


def build_rows(pages: list[ReadPage]) -> tuple[list[Row], list[Problem]]:
    flat, problems = _join_splits(sorted(pages, key=lambda p: p.page))
    rows: list[Row] = []
    section: str | None = None
    for on, pos, r in flat:
        if r.t == "section":
            section = section_key(r.d)
        elif r.t in ("summary_heading", "summary", "grand_total"):
            section = None
        row = Row(type=r.t, pages=on, pos=pos, section=section, description=r.d, line_no=r.n, qty=r.q)
        for field, text in (("unit_cents", r.u), ("amount_cents", r.a)):
            if text is None:
                continue
            try:
                setattr(row, field, parse_cents(text))
            except ValueError:
                problems.append(_bad(row, f"amount {text!r} cannot be read"))
        if row.amount_cents is None and r.a is None and r.t not in ("section", "summary_heading"):
            problems.append(_bad(row, "has no amount"))
        if r.t in ("charge", "refund") and (r.q is None) != (r.u is None):
            problems.append(_bad(row, "is missing its " + ("quantity" if r.q is None else "unit price")))
        rows.append(row)
    return rows, problems


def _bad(row: Row, what: str) -> Problem:
    label = row.description or row.type
    return Problem(kind="unreadable", pages=row.pages, reason=f'Page {row.pages[0]}: "{label}" {what}.')


def _off(kind: str, pages: list[int], what: str, printed: int, computed: int) -> Problem:
    reason = (
        f"Page {pages[-1]}: {what} is printed as {money(printed)} but the items add up to "
        f"{money(computed)} (difference {money(printed - computed)})."
    )
    return Problem(kind=kind, pages=sorted(set(pages)), reason=reason)


def reconcile(pages: list[ReadPage], lead: LeadReport | None = None) -> Verdict:
    rows, problems = build_rows(pages)
    sums: dict[str, int] = {}
    section_pages: dict[str, set[int]] = {}
    names: dict[str, str] = {}
    subtotals: dict[str, int] = {}
    checked_to: dict[str, int] = {}  # page of the last running total whose gap was already known
    gap: dict[str, int] = {}  # printed minus computed at that point; the same gap again is the same mistake
    bill_level = 0
    grand: list[Row] = []

    for r in rows:
        s, amount = r.section, r.amount_cents
        if r.type == "section":
            names.setdefault(s, r.description)
            sums.setdefault(s, 0)
        if s is not None:
            section_pages.setdefault(s, set()).update(r.pages)
        if amount is None:
            continue
        if r.type in COUNTED:
            if (r.type in NEGATIVE) != (amount < 0):
                problems.append(Problem(
                    kind="sign", pages=r.pages,
                    reason=f'Page {r.pages[0]}: "{r.description}" is a {r.type} but its amount is {money(amount)}.',
                ))  # fmt: skip
            if r.type in ("charge", "refund") and r.qty is not None and r.unit_cents is not None:
                expected = r.qty * abs(r.unit_cents)
                if expected != abs(amount):
                    problems.append(Problem(
                        kind="row_math", pages=r.pages,
                        reason=f'Page {r.pages[0]}: "{r.description}" is {r.qty} x {money(abs(r.unit_cents))} = '
                        f"{money(expected)} but is printed as {money(abs(amount))}.",
                    ))  # fmt: skip
            if s is None:
                bill_level += amount
            else:
                sums[s] = sums.get(s, 0) + amount
        elif r.type in ("carried", "subtotal"):
            total = sums.get(s, 0) if s is not None else 0
            # A new gap must have appeared after the last running total, so only those pages need a reread.
            suspects = [p for p in section_pages.get(s, set()) | set(r.pages) if p >= checked_to.get(s, 0)]
            if r.type == "subtotal" and s is not None:
                subtotals[s] = amount
            new_gap = amount - total
            if new_gap not in (0, gap.get(s, 0)):
                what = f'the total of "{names.get(s, "an unnamed section")}"'
                if r.type == "carried":
                    what = "the running total"
                kind = "carried" if r.type == "carried" else "section_total"
                problems.append(_off(kind, sorted(suspects), what, amount, total))
            gap[s], checked_to[s] = new_gap, r.pages[0]
        elif r.type == "summary":
            key = section_key(r.description)
            if key not in sums:
                problems.append(Problem(
                    kind="summary", pages=r.pages,
                    reason=f'Page {r.pages[0]}: the summary lists "{r.description}" but no such section was found.',
                ))  # fmt: skip
            elif amount - sums[key] not in (0, gap.get(key, 0)):
                problems.append(_off("summary", r.pages, f'"{r.description}" in the summary', amount, sums[key]))
        elif r.type == "grand_total":
            grand.append(r)

    for s, total in sums.items():
        if s not in subtotals:
            pages_ = sorted(section_pages[s])
            problems.append(Problem(
                kind="missing_total", pages=pages_,
                reason=f'Page {pages_[-1]}: no printed total was found for "{names.get(s, s)}" '
                f"(items add up to {money(total)}).",
            ))  # fmt: skip

    computed = sum(sums.values()) + bill_level
    printed = grand[-1].amount_cents if grand else None
    if not grand:
        last = max((p.page for p in pages), default=1)
        problems.append(Problem(
            kind="missing_total", pages=[last],
            reason=f"No grand total was found (items add up to {money(computed)}).",
        ))  # fmt: skip
    for g in grand:
        if g.amount_cents is not None and g.amount_cents != computed:
            adjustments = [p for r in rows if r.section is None and r.type in COUNTED for p in r.pages]
            problems.append(_off("grand_total", adjustments + g.pages, "the grand total", g.amount_cents, computed))

    if lead is not None and printed is not None:
        try:
            target = parse_cents(lead.grand_total)
        except ValueError:
            target = None
        if target != printed:
            problems.append(Problem(
                kind="lead", pages=sorted({lead.grand_total_page, *grand[-1].pages}),
                reason=f"Page {grand[-1].pages[0]}: two readings of the grand total disagree "
                f"({lead.grand_total} and {money(printed)}).",
            ))  # fmt: skip

    problems.sort(key=lambda p: (ORDER.index(p.kind), p.pages))
    n = sum(r.type in COUNTED for r in rows)
    reason = problems[0].reason if problems else f"All {n} items add up to the printed total of {money(printed)}."
    return Verdict(
        outcome="review" if problems else "accept", reason=reason, problems=problems, rows=rows,
        computed_cents=computed, printed_cents=printed,
    )  # fmt: skip
