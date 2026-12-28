"""Turns claims, payments and contract rates into findings. Every claim line ends with a finding, or its claim does."""

from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from pydantic import BaseModel

from ..models import money
from .balance import claim_problem, payment_gap
from .contracts import Contracts
from .match import Entry, Unclear, cancel_reversals, match_lines
from .models import Claim, ClaimLine, Evidence, Finding, LinePayment, Payment

LATE_AFTER = 30  # days
ANSWERS = {"1", "4", "19", "22"}  # primary, denied, primary and forwarded, reversal


class Money(BaseModel):
    """Where every cent received went. `received` equals the sum of the other lines, less `withheld`."""

    received: int = 0  # from files that were counted
    to_claims: int = 0
    to_unknown_claims: int = 0
    withheld: int = 0  # payment-level adjustments (PLB)
    unexplained: int = 0
    not_counted: int = 0  # files set aside because two versions disagree


class Report(BaseModel):
    as_of: date
    findings: list[Finding]
    money: Money


def receive(payments: list[Payment]) -> tuple[list[Payment], list[Payment], list[Finding]]:
    """Payments to count, payments set aside, and what was wrong with repeated files."""
    groups: dict[tuple[str, str], list[Payment]] = defaultdict(list)
    for p in sorted(payments, key=lambda p: (p.day, Path(p.file).stem)):
        groups[p.payer_id, p.trace].append(p)
    counted, aside, findings = [], [], []
    for (_, trace), same in groups.items():
        if any(p.content != same[0].content for p in same):
            aside += same
            for p in same:
                findings.append(Finding(
                    kind="unclear", file=p.file, amount=p.total, evidence=[Evidence(file=p.file, segments=p.segments)],
                    reason=f"Payment {trace} was received more than once with different content. No version was counted.",
                ))  # fmt: skip
            continue
        counted.append(same[0])
        for p in same[1:]:
            findings.append(Finding(
                kind="duplicate_file", file=p.file, amount=p.total,
                reason=f"Payment {trace} was already received in {same[0].file}. This copy was ignored.",
                evidence=[Evidence(file=x.file, segments=x.segments) for x in (same[0], p)],
            ))  # fmt: skip
    return counted, aside, findings


def run(claims: list[Claim], payments: list[Payment], contracts: Contracts, as_of: date) -> Report:
    counted, aside, findings = receive(payments)
    cash = Money(not_counted=sum(p.total for p in aside))
    by_number: dict[str, list[Claim]] = defaultdict(list)
    for c in claims:
        by_number[c.number].append(c)
    entries: dict[str, list[Entry]] = defaultdict(list)
    held: dict[str, list[Finding]] = defaultdict(list)  # claims that must not be checked, and why

    for p in counted:
        cash.received += p.total
        cash.withheld += sum(a.amount for a in p.adjustments)
        if gap := payment_gap(p):
            cash.unexplained += gap
            findings.append(Finding(
                kind="not_balanced", file=p.file, amount=abs(gap),
                reason=f"Payment {p.trace} is {money(p.total)} but its contents come to {money(p.total - gap)}.",
                evidence=[Evidence(file=p.file, segments=p.segments + [a.segment for a in p.adjustments])],
            ))  # fmt: skip
        for answer in p.claims:
            e = Entry(p, answer)
            if answer.number not in by_number:
                cash.to_unknown_claims += answer.paid
                findings.append(Finding(
                    kind="no_claim", claim=answer.number, amount=answer.paid, evidence=[e.evidence],
                    reason=f"{money(answer.paid)} was paid for claim {answer.number}, which was never sent.",
                ))  # fmt: skip
                continue
            cash.to_claims += answer.paid
            entries[answer.number].append(e)
            if held_for := _hold(e, by_number[answer.number]):
                held[answer.number].append(held_for)
    for p in aside:
        for answer in p.claims:
            if answer.number in by_number and not held[answer.number]:
                held[answer.number].append(Finding(
                    kind="unclear", claim=answer.number, evidence=[Entry(p, answer).evidence],
                    reason=f"Its payment {p.trace} was received in two versions that disagree.",
                ))  # fmt: skip

    for number, group in by_number.items():
        if not held[number]:
            try:
                _sendable(group)
            except Unclear as u:
                held[number].append(_unclear(number, u))
    standing: dict[str, list[Entry]] = {}
    cancelled: dict[str, list[Entry]] = {}
    for number in by_number:
        try:
            standing[number], cancelled[number] = cancel_reversals(entries[number])
        except Unclear as u:
            if not held[number]:
                held[number].append(_unclear(number, u))

    replaced = _replacements(by_number, entries, held)
    for number, group in by_number.items():
        if held[number]:
            findings += held[number]
            continue
        for claim in group:
            answers = standing[number]
            if len(group) == 2:  # an original and its replacement share the number
                answers = _own_answers(claim, group, standing[number], cancelled[number])
            if (new := replaced.get(id(claim))) is not None:
                findings.append(_closed(claim, new, answers, standing, cancelled, held, by_number))
                continue
            try:
                found = match_lines(claim, answers)
            except Unclear as u:
                findings.append(_unclear(number, u, claim))
                continue
            findings += [check_line(claim, x, found[x.no], contracts, as_of) for x in claim.lines]
    return Report(as_of=as_of, findings=findings, money=cash)


def _unclear(number: str, u: Unclear, claim: Claim | None = None) -> Finding:
    sent = [Evidence(file=claim.file, segments=claim.segments)] if claim else []
    return Finding(kind="unclear", claim=number, reason=u.reason, evidence=sent + u.evidence)


def _hold(e: Entry, group: list[Claim]) -> Finding | None:
    """A reason not to check this claim that shows in the answer alone."""
    c, kind, reason = e.answer, "unclear", None
    if problem := claim_problem(c):
        kind, reason = "not_balanced", problem
    elif c.status not in ANSWERS:
        reason = f"Claim status {c.status} is not supported."
    elif not c.is_reversal and (c.paid < 0 or any(x.paid < 0 for x in c.lines)):
        reason = "A negative amount was paid without being marked as a reversal."
    elif e.payment.payer_id not in {x.payer_id for x in group}:
        reason = f"The claim was sent to {group[0].payer} but answered by {e.payment.payer}."
    return Finding(kind=kind, claim=c.number, reason=reason, evidence=[e.evidence]) if reason else None


def _sendable(group: list[Claim]) -> None:
    where = [Evidence(file=c.file, segments=c.segments) for c in group]
    for c in group:
        if c.trouble:
            raise Unclear(f"This claim cannot be checked: {c.trouble}.", *where)
    if len(group) > 2 or (len(group) == 2 and sorted(c.frequency for c in group) != ["1", "7"]):
        raise Unclear(f"{len(group)} claims were sent with the same claim number.", *where)


def _replacements(by_number: dict, entries: dict, held: dict) -> dict[int, Claim]:
    """The replacement for each replaced claim, by the id() of the replaced claim."""
    numbers = {(e.payment.payer_id, e.answer.payer_number): n for n, found in entries.items() for e in found}
    replaced: dict[int, Claim] = {}
    for number, group in by_number.items():
        for new in group:
            if new.frequency != "7" or held[number]:
                continue
            old_number = numbers.get((new.payer_id, new.replaces or ""))
            old = [c for c in by_number.get(old_number, []) if c is not new and c.frequency in ("1", "7")]
            if len(old) != 1 or id(old[0]) in replaced:
                why = "It replaces a claim that cannot be found." if len(old) != 1 else "Two claims replace the same claim."
                where = Evidence(file=new.file, segments=new.segments)
                held[number].append(_unclear(number, Unclear(why, where)))
                continue
            replaced[id(old[0])] = new
    return replaced


def _own_answers(claim: Claim, group: list[Claim], standing: list[Entry], cancelled: list[Entry]) -> list[Entry]:
    """Split answers between an original and a replacement that share a claim number."""
    old = next(c.replaces for c in group if c.frequency == "7")
    if any(e.answer.payer_number == old for e in cancelled):  # the original's payment was reversed
        mine = [] if claim.frequency == "1" else standing
    else:
        mine = [e for e in standing if (e.answer.payer_number == old) == (claim.frequency == "1")]
    return mine


def _closed(claim: Claim, new: Claim, answers: list[Entry], standing: dict, cancelled: dict, held: dict, by_number: dict):
    """A replaced claim. If both versions were paid, the first payment was never taken back."""
    paid = sum(e.answer.paid for e in answers)
    where = [Evidence(file=c.file, segments=c.segments) for c in (claim, new)] + [e.evidence for e in answers]
    theirs = standing.get(new.number, [])
    if len(by_number[new.number]) == 2:
        theirs = _own_answers(new, by_number[new.number], theirs, cancelled.get(new.number, []))
    if paid and any(e.answer.paid for e in theirs) and not held[new.number]:
        return Finding(
            kind="overpaid", claim=claim.number, amount=paid, evidence=where,
            reason=f"This claim was replaced and the replacement was paid, but the first {money(paid)} was not taken back.",
        )  # fmt: skip
    return Finding(kind="replaced", claim=claim.number, reason="Closed by a replacement claim.", evidence=where)


def check_line(
    claim: Claim, line: ClaimLine, answers: list[tuple[Entry, LinePayment]], contracts: Contracts, as_of: date
) -> Finding:
    where = [Evidence(file=claim.file, segments=claim.segments + line.segments)]
    for e, x in answers:
        where.append(Evidence(file=e.payment.file, segments=sorted({*e.answer.segments, *x.segments})))

    def finding(kind: str, reason: str, amount: int = 0, **k) -> Finding:
        return Finding(kind=kind, claim=claim.number, line=line.no, amount=amount, reason=reason, evidence=where, **k)

    if not answers:
        days = (as_of - claim.sent).days
        kind = "no_response" if days > LATE_AFTER else "waiting"
        return finding(kind, f"No answer {days} days after the claim was sent.", line.charge)

    paid = sum(x.paid for _, x in answers)
    share = max(x.patient_share for _, x in answers)  # the patient owes once, however often the insurer pays
    if line.charge == 0 and paid == 0:
        return finding("paid_as_agreed", "Nothing was charged and nothing was paid.", expected=0, actual=share)
    if paid == 0 and share == 0:
        reasons = ", ".join(dict.fromkeys(a.label for _, x in answers for a in x.adjustments))
        return finding("denied", f"Nothing was allowed. Reasons given: {reasons}.", line.charge)

    rate = contracts.find(claim.payer_id, line)
    if rate is None:
        what = " ".join([line.code, *line.modifiers])
        return finding("no_rate", f"The contract has no usable rate for {what} on {line.day}.", line.charge)
    expected = min(rate.cents * line.units, line.charge)
    actual = paid + share
    known = dict(expected=expected, actual=actual)
    says = f"The contract allows {money(expected)}. The insurer allowed {money(actual)}: {money(paid)} paid and {money(share)} left to the patient."  # noqa: E501
    if actual == expected:
        return finding("paid_as_agreed", says, **known)
    if actual > expected:
        times = sum(x.paid > 0 for _, x in answers)
        return finding("overpaid", says + (f" It was paid {times} times." if times > 1 else ""), actual - expected, **known)
    others: Counter = Counter()
    for a in answers[-1][1].adjustments:
        if a.label != "CO-45" and not a.is_patient_share and a.amount > 0:
            others[a.label] += a.amount
    named = "".join(f" {money(v)} was reduced for reason {k}, which may be legitimate." for k, v in others.items())
    return finding("underpaid", says + named, expected - actual, **known)
