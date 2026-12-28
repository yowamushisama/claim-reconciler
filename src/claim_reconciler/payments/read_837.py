"""Reads professional claims (837P). Only the segments the engine uses; the rest are counted as unused."""

from collections import Counter

from .models import Claim, ClaimLine
from .x12 import BadFile, Segment, transactions

QUALIFIED = {"NM1", "REF", "DTP", "DTM", "N1", "AMT"}  # named with their qualifier when reported as unused


def label(s: Segment) -> str:
    return f"{s.id}*{s.get(1)}" if s.id in QUALIFIED else s.id


def person(s: Segment) -> str:
    return " ".join(x for x in (s.get(4), s.get(3)) if x)


def read_claims(text: str, file: str) -> tuple[list[Claim], Counter]:
    claims: list[Claim] = []
    unused: Counter = Counter()
    dated: set[int] = set()  # lines that had a service date
    for t in transactions(text):
        if t.kind != "837":
            raise BadFile(f"this is an {t.kind} file, not an 837")
        sent = None
        provider = patient = payer = payer_id = ""
        claim: Claim | None = None  # the open claim, until the next HL
        line: ClaimLine | None = None

        def trouble(what: str) -> None:
            claim.trouble = claim.trouble or what  # noqa: B023

        for s in t.segments:
            match s.id, s.get(1):
                case "BHT", _:
                    sent = s.day(4)
                case "HL", _:
                    claim = line = None
                    if s.get(3) == "22":
                        patient = payer = payer_id = ""
                case "SBR", rank:
                    if claim:
                        trouble("it has a second insurer, which is not supported")
                    elif rank != "P":
                        raise BadFile(f"segment {s.n}: only claims to a primary insurer are supported")
                case "NM1", "85" if claim is None:
                    provider = person(s)
                case "NM1", "IL" | "QC" if claim is None:
                    patient = person(s)
                case "NM1", "PR" if claim is None:
                    payer, payer_id = person(s), s.need(9)
                case "CLM", _:
                    if sent is None or not payer_id:
                        raise BadFile(f"segment {s.n}: the claim has no sending date or no insurer")
                    place = s.parts(5)
                    claim = Claim(
                        file=file, number=s.need(1), charge=s.cents(2), frequency=place[2] if len(place) > 2 else "",
                        payer_id=payer_id, payer=payer, provider=provider, patient=patient, sent=sent, segments=[s.n],
                    )  # fmt: skip
                    line = None
                    claims.append(claim)
                    if claim.frequency not in ("1", "7"):
                        trouble(f"claim type {claim.frequency!r} is not supported")
                case "REF", "F8" if claim:
                    claim.replaces = s.need(2)
                    claim.segments.append(s.n)
                case "HI", _ if claim:
                    codes = [s.parts(i) for i in range(1, len(s.elements)) if s.get(i)]
                    claim.diagnoses += [c[1] for c in codes if len(c) > 1]
                case "LX", number if claim:
                    line = ClaimLine(no=s.need(1), ref=number, code="", modifiers=[], charge=0, units=0,
                                     day=claim.sent, segments=[s.n])  # fmt: skip
                    claim.lines.append(line)
                case "SV1", _ if line:
                    service = s.parts(1)
                    if len(service) < 2 or not service[1]:
                        raise BadFile(f"segment {s.n}: the service line has no code")
                    line.code, line.modifiers = service[1], [m for m in service[2:6] if m]
                    line.charge = s.cents(2)
                    line.segments.append(s.n)
                    if s.get(3) != "UN" or not s.get(4).isdecimal() or int(s.get(4)) < 1:
                        trouble(f"line {line.no} is not billed in whole units")
                    else:
                        line.units = int(s.get(4))
                case "DTP", "472" if line:
                    days = s.need(3).split("-")
                    if s.get(2) == "RD8" and len(days) == 2 and days[0] == days[1]:
                        s = Segment(s.n, (*s.elements[:3], days[0]), s.component)
                    elif s.get(2) != "D8":
                        trouble(f"line {line.no} covers more than one day")
                        continue
                    line.day = s.day(3)
                    line.segments.append(s.n)
                    dated.add(id(line))
                case "REF", "6R" if line:
                    line.ref = s.need(2)
                    line.segments.append(s.n)
                case _:
                    unused[label(s)] += 1

    for c in claims:
        for x in c.lines:
            if not x.code:
                raise BadFile(f"claim {c.number}: line {x.no} has no service")
        if c.trouble:
            continue
        if any(id(x) not in dated for x in c.lines):
            c.trouble = "a line has no service date"
            continue
        if not c.lines:
            c.trouble = "it has no service lines"
        elif sum(x.charge for x in c.lines) != c.charge:
            c.trouble = "its lines do not add up to its total"
        elif len({x.ref for x in c.lines}) != len(c.lines):
            c.trouble = "two of its lines have the same line number"
    return claims, unused
