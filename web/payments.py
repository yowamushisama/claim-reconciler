"""Payment checks for the demo site. Every answer comes from the real engine, run on files in web/examples/payments."""

import json
import re
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from functools import cache
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from claim_reconciler.models import money
from claim_reconciler.payments.balance import claim_problem
from claim_reconciler.payments.check import Report, run
from claim_reconciler.payments.contracts import Contracts, Rate
from claim_reconciler.payments.models import Claim, ClaimPayment, Finding, Payment
from claim_reconciler.payments.read_835 import read_payments
from claim_reconciler.payments.read_837 import read_claims

DATA = Path(__file__).parent / "examples" / "payments"
END = "~\n"
FINE = {"paid_as_agreed", "waiting", "replaced"}
CHANGEABLE = {"paid_as_agreed", "underpaid", "overpaid", "not_balanced"}
FOR_A_PERSON = {"unclear", "not_balanced", "no_claim", "no_rate"}
REASONS = {
    "CO-16": "claim is missing information", "CO-29": "sent too late", "CO-45": "above the contract rate",
    "CO-97": "included in another service", "CO-197": "no prior approval", "CO-253": "federal payment cut",
    "PR-1": "deductible", "PR-2": "coinsurance", "PR-3": "copay", "PR-204": "not covered by the plan",
}  # fmt: skip
SEGMENTS = {
    "BPR": "Payment total and date", "TRN": "Payment number", "N1": "Insurer", "PLB": "Taken from the whole payment",
    "CLM": "Claim number and total charge", "HI": "Diagnosis", "LX": "Next line", "SV1": "Service, charge and units",
    "DTP": "Service date", "DTM": "Service date", "REF*6R": "Line number", "REF*F8": "Claim being replaced",
    "CLP": "Answer: status, charge, paid, patient owes", "SVC": "Service, charge and paid",
}  # fmt: skip
router = APIRouter(prefix="/api/payments")


@dataclass(frozen=True)
class Books:
    """A set of files and what the engine says about them."""

    claims: list[Claim]
    payments: list[Payment]
    contracts: Contracts
    texts: dict[str, list[str]]  # segments of each file, in order
    report: Report


@cache
def about() -> dict:
    return json.loads((DATA / "about.json").read_text(encoding="utf-8"))


@cache
def books() -> Books:
    texts = {p.name: p.read_text(encoding="utf-8") for p in sorted([*DATA.glob("sent/*"), *DATA.glob("received/*")])}
    claims = [c for name, t in texts.items() if name.endswith(".837") for c in read_claims(t, name)[0]]
    payments = [p for name, t in texts.items() if name.endswith(".835") for p in read_payments(t, name)[0]]
    contracts = Contracts.load(DATA / "contracts.json")
    report = run(claims, payments, contracts, date.fromisoformat(about()["as_of"]))
    return Books(claims, payments, contracts, {n: t.split(END) for n, t in texts.items()}, report)


def service(code: str) -> str:
    return about()["services"].get(code, "Service not in the contract")


def day(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def editable(b: Books, claims: list[Claim], answers: list[tuple[Payment, ClaimPayment]]) -> Rate | None:
    """The contract rate, if this case is simple enough to change by hand: one line, one answer, one CO-45."""
    if len(claims) != 1 or len(answers) != 1 or len(claims[0].lines) != 1 or len(answers[0][1].lines) != 1:
        return None
    a = answers[0][1]
    if a.status != "1" or a.adjustments or [x.label for x in a.lines[0].adjustments].count("CO-45") != 1:
        return None
    if {f.kind for f in b.report.findings if f.claim == a.number} - CHANGEABLE:
        return None
    return b.contracts.find(claims[0].payer_id, claims[0].lines[0])


def meaning(parts: list[str]) -> str:
    if parts[0] == "CAS":
        reasons = [REASONS.get(f"{parts[1]}-{r}", f"reason {parts[1]}-{r}") for r in parts[2::3]]
        return "Adjustment: " + ", ".join(reasons)
    return SEGMENTS.get("*".join(parts[:2])) or SEGMENTS.get(parts[0], "")


def show_finding(f: Finding) -> dict:
    return dict(
        kind=f.kind, line=f.line, amount=money(f.amount), reason=f.reason,
        expected=None if f.expected is None else money(f.expected), actual=None if f.actual is None else money(f.actual),
    )  # fmt: skip


def show_evidence(b: Books, findings: list[Finding], changed: set[tuple[str, int]]) -> list[dict]:
    used: dict[str, set[int]] = {}
    for f in findings:
        for e in f.evidence:
            used.setdefault(e.file, set()).update(e.segments)
    shown = []
    for file, numbers in used.items():
        rows, last = [], None
        for n in sorted(numbers):
            if last and n - last <= 2:  # show a skipped segment, but not a long run of them
                rows += [(m, False) for m in range(last + 1, n)]
            rows.append((n, True))
            last = n
        shown.append(dict(file=file, segments=[
            dict(n=n, text=(t := b.texts[file][n - 1]) + "~", used=is_used, changed=(file, n) in changed,
                 means=meaning(t.split("*")))
            for n, is_used in rows
        ]))  # fmt: skip
    return shown


def describe(b: Books, key: str, changed: set[tuple[str, int]] = frozenset()) -> dict:
    """Everything the page shows about one claim, or about one file when the problem is the file."""
    findings = [f for f in b.report.findings if key in (f.claim, f.file)]
    if not findings:
        raise HTTPException(404, "No such claim")
    findings.sort(key=lambda f: f.kind in FINE)
    claims = [c for c in b.claims if c.number == key]
    answers = [(p, a) for p in sorted(b.payments, key=lambda p: (p.day, p.file)) for a in p.claims if a.number == key]
    ignored = {f.file: f.kind for f in b.report.findings if f.file and f.kind in ("duplicate_file", "unclear")}
    rate = editable(b, claims, answers)
    shown = dict(
        key=key,
        is_file=any(f.file == key for f in findings),
        findings=[show_finding(f) for f in findings],
        evidence=show_evidence(b, findings, changed),
        balances=all(claim_problem(a) is None for _, a in answers) if answers else None,
        claims=[], payments=[], contract=[], edit=None,
    )  # fmt: skip
    for c in claims:
        shown["claims"].append(dict(
            type="Replacement claim" if c.frequency == "7" else "Claim", sent=day(c.sent), insurer=c.payer.title(),
            total=money(c.charge),
            lines=[dict(no=x.no, code=" ".join([x.code, *x.modifiers]), name=service(x.code), day=day(x.day), units=x.units,
                        charge=money(x.charge)) for x in c.lines],
        ))  # fmt: skip
    for p, a in answers:
        parts = a.lines or [a]
        shown["payments"].append(dict(
            type="Reversal" if a.is_reversal else "Payment", insurer=p.payer.title(), day=day(p.day), trace=p.trace,
            note={"duplicate_file": "Duplicate file, ignored", "unclear": "Set aside"}.get(ignored.get(p.file)),
            paid=money(a.paid),
            lines=[dict(
                code=" ".join([x.code, *x.modifiers]) if a.lines else "Whole claim",
                charge=money(x.charge), paid=money(x.paid),
                adjustments=[dict(label=y.label, means=REASONS.get(y.label, "other reason"), amount=money(-y.amount))
                             for y in x.adjustments]) for x in parts],
        ))  # fmt: skip
    for x in claims[-1].lines if claims else []:
        r = b.contracts.find(claims[-1].payer_id, x)
        shown["contract"].append(dict(
            code=" ".join([x.code, *x.modifiers]), units=x.units, rate=money(r.cents) if r else None,
            dates=f"{day(r.start)} to {day(r.end)}" if r else None,
            allowed=money(min(r.cents * x.units, x.charge)) if r else None, capped=bool(r and r.cents * x.units > x.charge),
        ))  # fmt: skip
    if rate:
        line = answers[0][1].lines[0]
        cut = next(x.amount for x in line.adjustments if x.label == "CO-45")
        gap = line.charge - sum(x.amount for x in line.adjustments) - line.paid
        shown["edit"] = dict(
            paid=plain(line.paid), adjustment=plain(cut), rate=plain(rate.cents), gap=money(abs(gap)), gap_is_short=gap > 0,
            adjustment_to_fit=plain(cut + gap) if gap and cut + gap >= 0 else None,
        )  # fmt: skip
    return shown


def plain(cents: int) -> str:
    return money(cents).replace("$", "").replace(",", "")


def typed(text: str) -> int:
    """An amount as a visitor types it: 450, 450.5, $1,450.00."""
    s = text.strip().replace("$", "").replace(",", "")
    if not re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,2})?", s):
        raise HTTPException(422, "Enter an amount such as 450 or 450.25.")
    whole, _, part = s.partition(".")
    return int(whole) * 100 + int(part.ljust(2, "0"))


class Change(BaseModel):
    paid: str = Field(max_length=20)
    adjustment: str = Field(max_length=20)
    rate: str = Field(max_length=20)


@router.get("")
def summary() -> dict:
    b = books()
    payer = {c.number: c.payer for c in b.claims} | {p.file: p.payer for p in b.payments}
    payer = {a.number: p.payer for p in b.payments for a in p.claims} | payer
    short = [f.amount for f in b.report.findings if f.kind == "underpaid"]
    return dict(
        opens_on=about()["opens_on"],
        as_of=day(b.report.as_of),
        claims=len(b.claims),
        received=money(b.report.money.received),
        underpaid=money(sum(short)),
        underpaid_lines=len(short),
        for_a_person=sum(f.kind in FOR_A_PERSON for f in b.report.findings),
        kinds=Counter(f.kind for f in b.report.findings),
        findings=[dict(key=f.claim or f.file, kind=f.kind, line=f.line, amount=money(f.amount),
                       insurer=payer[f.claim or f.file].title())
                  for f in sorted(b.report.findings, key=lambda f: -f.amount)],
    )  # fmt: skip


@router.get("/{key}")
def one(key: str) -> dict:
    return describe(books(), key)


@router.post("/{key}/check")
def check(key: str, change: Change) -> dict:
    """Write the visitor's amounts into the payment file and the contract, then run the engine on them."""
    b = books()
    describe(b, key)  # 404 if there is no such claim
    claims = [c for c in b.claims if c.number == key]
    answers = [(p, a) for p in b.payments for a in p.claims if a.number == key]
    rate = editable(b, claims, answers)
    if rate is None:
        raise HTTPException(422, "This claim cannot be changed.")
    paid, adjustment, new_rate = typed(change.paid), typed(change.adjustment), typed(change.rate)
    payment, answer = answers[0]
    old_cut = next(x.amount for x in answer.lines[0].adjustments if x.label == "CO-45")
    file, texts = payment.file, b.texts[payment.file].copy()
    changed: set[tuple[str, int]] = set()

    def put(n: int, i: int, cents: int) -> None:
        parts = texts[n - 1].split("*")
        parts[i] = plain(cents)
        texts[n - 1] = "*".join(parts)
        changed.add((file, n))

    if paid != answer.paid:
        put(answer.segments[0], 4, paid)
        put(answer.lines[0].segments[0], 3, paid)
    if adjustment != old_cut:
        n = next(n for n in answer.lines[0].segments if texts[n - 1].startswith("CAS*CO*"))
        put(n, texts[n - 1].split("*").index("45", 2) + 1, adjustment)
    [again] = [p for p in read_payments(END.join(texts), file)[0] if p.trace == payment.trace]
    mine = [a for a in again.claims if a.number == key]
    # Other claims in the same payment are left out, so the payment total is this claim's amount.
    again = again.model_copy(update=dict(claims=mine, total=mine[0].paid, adjustments=[]))
    contracts = Contracts([rate.model_copy(update=dict(cents=new_rate))])
    report = run(claims, [again], contracts, b.report.as_of)
    edited = replace(b, claims=claims, payments=[again], contracts=contracts, texts=b.texts | {file: texts}, report=report)
    return describe(edited, key, changed)
