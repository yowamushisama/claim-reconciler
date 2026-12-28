"""Reads payments (835). Only the segments the engine uses; the rest are counted as unused."""

from collections import Counter

from .models import Adjustment, ClaimPayment, LinePayment, Payment, PaymentAdjustment
from .read_837 import label
from .x12 import BadFile, Segment, transactions


def read_adjustments(s: Segment) -> list[Adjustment]:
    """One CAS holds a group and up to six sets of reason, amount and quantity."""
    found = [
        Adjustment(group=s.need(1), reason=s.need(i), amount=s.cents(i + 1))
        for i in range(2, len(s.elements), 3)
        if s.get(i) or s.get(i + 1)
    ]
    if not found:
        raise BadFile(f"segment {s.n}: the adjustment is empty")
    return found


def read_payments(text: str, file: str) -> tuple[list[Payment], Counter]:
    payments: list[Payment] = []
    unused: Counter = Counter()
    for t in transactions(text):
        if t.kind != "835":
            raise BadFile(f"this is an {t.kind} file, not an 835")
        total = day = None
        trace = payer = payer_id = ""
        head: list[int] = []
        claims: list[ClaimPayment] = []
        extra: list[PaymentAdjustment] = []
        claim: ClaimPayment | None = None
        line: LinePayment | None = None
        for s in t.segments:
            match s.id, s.get(1):
                case "BPR", _:
                    total, day = s.cents(2), s.day(16)
                    head.append(s.n)
                case "TRN", _:
                    trace = s.need(2)
                    head.append(s.n)
                case "N1", "PR":
                    payer, payer_id = s.get(2), s.get(4) or s.need(2)
                    head.append(s.n)
                case "LX", _:
                    claim = line = None
                case "CLP", _:
                    claim = ClaimPayment(
                        number=s.need(1), status=s.need(2), charge=s.cents(3), paid=s.cents(4),
                        patient=s.cents(5) if s.get(5) else 0, payer_number=s.need(7), segments=[s.n],
                    )  # fmt: skip
                    line = None
                    claims.append(claim)
                case "SVC", _ if claim:
                    service = s.parts(1)
                    if len(service) < 2 or not service[1]:
                        raise BadFile(f"segment {s.n}: the service line has no code")
                    line = LinePayment(
                        code=service[1], modifiers=[m for m in service[2:6] if m], charge=s.cents(2), paid=s.cents(3),
                        segments=[s.n],
                    )  # fmt: skip
                    claim.lines.append(line)
                case "CAS", _ if claim:
                    place = line or claim
                    place.adjustments += read_adjustments(s)
                    place.segments.append(s.n)
                case "DTM", "472" if line:
                    line.day = s.day(2)
                    line.segments.append(s.n)
                case "REF", "6R" if line:
                    line.ref = s.need(2)
                    line.segments.append(s.n)
                case "PLB", _:
                    claim = line = None
                    for i in range(3, len(s.elements), 2):
                        if s.get(i) or s.get(i + 1):
                            reason, _, reference = s.need(i).partition(s.component)
                            extra.append(PaymentAdjustment(
                                reason=reason, reference=reference, amount=s.cents(i + 1), segment=s.n))  # fmt: skip
                case _:
                    unused[label(s)] += 1
        if total is None or not trace or not payer_id:
            raise BadFile("the payment has no total, no trace number or no insurer")
        payments.append(Payment(
            file=file, payer_id=payer_id, payer=payer, trace=trace, day=day, total=total, claims=claims,
            adjustments=extra, segments=head, content=t.content,
        ))  # fmt: skip
    return payments, unused
