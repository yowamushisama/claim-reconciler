"""Connects payments to claims. Anything that would need a guess raises Unclear."""

from collections import Counter
from dataclasses import dataclass

from ..models import money
from .models import Claim, ClaimPayment, Evidence, LinePayment, Payment


class Unclear(Exception):
    def __init__(self, reason: str, *evidence: Evidence):
        super().__init__(reason)
        self.reason, self.evidence = reason, list(evidence)


@dataclass(eq=False)
class Entry:
    """One answer to one claim, and the payment that carried it."""

    payment: Payment
    answer: ClaimPayment

    @property
    def evidence(self) -> Evidence:
        return Evidence(file=self.payment.file, segments=sorted(self.answer.all_segments))


def signature(c: ClaimPayment, sign: int) -> tuple:
    def adjusted(items: list) -> list:
        return sorted((a.group, a.reason, sign * a.amount) for a in items)

    lines = sorted((x.code, sorted(x.modifiers), sign * x.charge, sign * x.paid, adjusted(x.adjustments)) for x in c.lines)
    return sign * c.charge, sign * c.paid, adjusted(c.adjustments), lines


def cancel_reversals(entries: list[Entry]) -> tuple[list[Entry], list[Entry]]:
    """Entries still standing, and entries cancelled by a reversal. Entries must be in the order received."""
    standing: list[Entry] = []
    cancelled: list[Entry] = []
    for e in entries:
        if not e.answer.is_reversal:
            standing.append(e)
            continue
        same = [x for x in standing if signature(x.answer, 1) == signature(e.answer, -1)]
        same = [x for x in same if x.answer.payer_number == e.answer.payer_number] or same
        if not same:
            raise Unclear(f"A reversal of {money(e.answer.paid)} does not match any earlier payment.", e.evidence)
        standing.remove(same[-1])
        cancelled.append(same[-1])
    return standing, cancelled


def match_lines(claim: Claim, entries: list[Entry]) -> dict[str, list[tuple[Entry, LinePayment]]]:
    """Answers for each claim line, by line number."""
    found: dict[str, list[tuple[Entry, LinePayment]]] = {x.no: [] for x in claim.lines}
    for e in entries:
        used: Counter = Counter()
        for x in _line_answers(claim, e):
            no = _find_line(claim, e, x)
            used[no] += 1
            if used[no] > 1:
                raise Unclear(f"Two answers in one payment point to line {no}.", e.evidence)
            found[no].append((e, x))
    return found


def _line_answers(claim: Claim, e: Entry) -> list[LinePayment]:
    """The answer's lines, with claim-level adjustments moved to a line only when there is no choice of line."""
    c = e.answer
    if len(c.lines) == 1:
        x = c.lines[0]
        return [x.model_copy(update={
            "paid": c.paid, "adjustments": x.adjustments + c.adjustments, "segments": c.segments + x.segments})]  # fmt: skip
    if c.lines:
        if c.adjustments:
            raise Unclear("An adjustment applies to the whole claim, so the amount for each line is unknown.", e.evidence)
        return c.lines
    if c.charge != claim.charge:
        raise Unclear("The payment has no lines and its charge differs from the claim.", e.evidence)
    if len(claim.lines) > 1 and (c.paid or any(a.is_patient_share for a in c.adjustments)):
        raise Unclear("The payment does not say how much belongs to each line.", e.evidence)
    return [
        LinePayment(
            ref=x.ref, code=x.code, modifiers=x.modifiers, charge=x.charge, paid=c.paid, day=x.day,
            adjustments=c.adjustments, segments=c.segments)
        for x in claim.lines
    ]  # fmt: skip


def _find_line(claim: Claim, e: Entry, x: LinePayment) -> str:
    if x.ref is not None:
        line = next((y for y in claim.lines if y.ref == x.ref), None)
        if line is None:
            raise Unclear(f"The payment answers line {x.ref!r}, which is not on the claim.", e.evidence)
        if (line.code, sorted(line.modifiers)) != (x.code, sorted(x.modifiers)):
            sent, back = " ".join([line.code, *line.modifiers]), " ".join([x.code, *x.modifiers])
            raise Unclear(f"Line {line.no} was billed as {sent} but answered as {back}.", e.evidence)
        if line.charge != x.charge:
            raise Unclear(f"Line {line.no} was billed {money(line.charge)}, not {money(x.charge)}.", e.evidence)
        return line.no
    fits = [
        y for y in claim.lines
        if (y.code, sorted(y.modifiers), y.charge) == (x.code, sorted(x.modifiers), x.charge) and x.day in (None, y.day)
    ]  # fmt: skip
    if len(fits) != 1:
        many = f"{len(fits)} claim lines fit" if fits else "no claim line fits"
        raise Unclear(f"An answer for {x.code} has no line number and {many}.", e.evidence)
    return fits[0].no
