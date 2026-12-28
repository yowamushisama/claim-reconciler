"""Do the insurer's own numbers add up? No claim or contract is needed to answer this."""

from ..models import money
from .models import ClaimPayment, Payment


def claim_problem(c: ClaimPayment) -> str | None:
    for x in c.lines:
        left = x.charge - sum(a.amount for a in x.adjustments)
        if left != x.paid:
            return (
                f"The line for {x.code} leaves {money(left)} after its adjustments but is paid {money(x.paid)} "
                f"(difference {money(left - x.paid)})."
            )
    if c.lines and (total := sum(x.charge for x in c.lines)) != c.charge:
        return f"The lines are charged {money(total)} in total but the claim is charged {money(c.charge)}."
    every = c.adjustments + [a for x in c.lines for a in x.adjustments]
    left = c.charge - sum(a.amount for a in every)
    if left != c.paid:
        return (
            f"The claim leaves {money(left)} after its adjustments but is paid {money(c.paid)} "
            f"(difference {money(left - c.paid)})."
        )
    share = sum(a.amount for a in every if a.group == "PR")
    if not c.is_reversal and share != c.patient:
        return f"The patient is said to owe {money(c.patient)} but the patient adjustments come to {money(share)}."
    return None


def payment_gap(p: Payment) -> int:
    """Money in the payment that its claims and payment-level adjustments do not explain. Zero if it balances."""
    return p.total - (sum(c.paid for c in p.claims) - sum(a.amount for a in p.adjustments))
