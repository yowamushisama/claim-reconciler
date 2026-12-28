"""Makes synthetic claims, payments and contract rates, with an answer file.

    python -m claims.generate dev
Everything is invented: insurers, clinic, patients, codes, descriptions and prices. The answer is written down at the
moment each problem is planted. Nothing here uses the engine, so a mistake in one does not hide a mistake in the other.
"""

import argparse
import hashlib
import json
import random
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).parent
AS_OF = date(2026, 12, 1)
PAYERS = {"MER": "MERIDIAN HEALTH", "CAS": "CASCADE MUTUAL"}
CLINIC = "EXAMPLE CLINIC"
CODES = {  # code: (description, contract rate in cents)
    "X1001": ("Office visit, short", 7450), "X1002": ("Office visit, standard", 11220),
    "X1003": ("Office visit, long", 16875), "X1004": ("New patient visit", 14310),
    "X2001": ("Blood panel, basic", 1835), "X2002": ("Blood panel, full", 2960),
    "X2003": ("Urine test", 640), "X3001": ("Joint injection", 9125),
    "X3002": ("Skin lesion removal", 13780), "X4001": ("Heart tracing", 2215),
    "X4002": ("Breathing test", 3590), "X5001": ("Therapy, 15 minutes", 3305),
}  # fmt: skip
PRICED_MODIFIER = {"X3001": "50", "X3002": "50"}  # both sides: 150% of the rate
FIRST = ["ALEX", "SAM", "JORDAN", "CASEY", "RILEY", "MORGAN", "TAYLOR", "JAMIE", "ROBIN", "DREW"]
LAST = ["SAMPLE", "EXAMPLE", "TESTER", "DEMO", "MOCK", "SPECIMEN", "PLACEHOLDER", "MODEL"]

# How many claims of each kind. The rest of the 200 are paid correctly.
PLAN = {
    "underpaid": 16, "underpaid_other_reason": 4, "old_rate": 4, "units_cut": 4, "overpaid": 4, "denied": 10,
    "denied_patient": 2, "deductible": 6, "billed_below": 5, "split": 5, "split_missing": 2, "reversed": 5,
    "reversed_still_short": 3, "paid_twice": 3, "no_response": 5, "not_balanced": 3, "no_line_numbers": 4,
    "identical_lines": 2, "code_changed": 2, "wrong_payer": 1, "no_rate": 3, "zero_charge": 3, "replaced_new": 3,
    "replaced_same": 3, "replaced_both_paid": 2, "lost_reversal": 1, "second_insurer": 1, "in_conflict": 3,
}  # fmt: skip


def x12_money(cents: int) -> str:
    """Written the way X12 does it: 1000, 1000.5, 1000.55."""
    sign, cents = "-" if cents < 0 else "", abs(cents)
    return sign + f"{cents // 100}.{cents % 100:02d}".rstrip("0").rstrip(".")


def ymd(d: date) -> str:
    return f"{d:%Y%m%d}"


class World:
    def __init__(self, seed: int, claims: int, style: dict):
        self.rng, self.size, self.style = random.Random(seed), claims, style
        self.answers: list[dict] = []
        self.claims: list[dict] = []
        self.payments: dict[tuple[str, date, str], list[dict]] = {}
        self.rates, self.n, self.icn = self.make_rates(), 0, 0

    # Contract

    def make_rates(self) -> list[dict]:
        rates = []
        for payer, factor in (("MER", 100), ("CAS", 92)):
            for code, (_, base) in CODES.items():
                change = date(2026, self.rng.choice([4, 6, 7, 9]), 1)
                old = base * factor // 100
                new = old + self.rng.choice([-1, 1, 1, 1]) * (old * self.rng.randint(2, 6) // 100 + 1)
                for modifier in ("", PRICED_MODIFIER.get(code)):
                    if modifier is None:
                        continue
                    before = (old, date(2026, 1, 1), change - timedelta(1))
                    for cents, start, end in (before, (new, change, date(2026, 12, 31))):
                        cents = cents * 3 // 2 if modifier else cents
                        rate = dict(payer_id=payer, code=code, modifier=modifier, cents=cents)
                        rates.append(rate | dict(start=start.isoformat(), end=end.isoformat()))
        return rates

    def rate(self, payer: str, code: str, modifier: str, day: date) -> int:
        [r] = [r for r in self.rates if (r["payer_id"], r["code"], r["modifier"]) == (payer, code, modifier)
               and r["start"] <= day.isoformat() <= r["end"]]  # fmt: skip
        return r["cents"]

    # Claims

    def line(self, payer: str, day: date, code: str | None = None) -> dict:
        code = code or self.rng.choice(list(CODES))
        modifiers, priced = [], ""
        if code in PRICED_MODIFIER and self.rng.random() < 0.4:
            priced = PRICED_MODIFIER[code]
            modifiers.append(priced)
        if self.rng.random() < 0.2:
            modifiers.insert(0, "25")  # not priced by the contract
        units = self.rng.choice([2, 3, 4]) if code == "X5001" else 1
        allowed = self.rate(payer, code, priced, day) * units
        charge = (allowed * self.rng.randint(125, 190) // 100) // 100 * 100 + self.rng.choice([0, 0, 50, 25])
        return dict(code=code, modifiers=modifiers, priced=priced, units=units, charge=max(charge, allowed), allowed=allowed,
                    day=day)  # fmt: skip

    def claim(self, lines: int | None = None, first_month: int = 1, last_month: int = 10, **k) -> dict:
        self.n += 1
        payer = self.rng.choice(list(PAYERS))
        day = date(2026, self.rng.randint(first_month, last_month), self.rng.randint(1, 28))
        codes = self.rng.sample(list(CODES), lines or self.rng.choice([1, 1, 2, 2, 3, 4]))
        c = dict(number=f"{self.style['prefix']}{self.n:05d}", payer=payer, frequency="1", replaces=None, refs=True,
                 patient=(self.rng.choice(LAST), self.rng.choice(FIRST)), sent=self.batch_day(day),
                 lines=[self.line(payer, day, code) for code in codes]) | k  # fmt: skip
        self.claims.append(c)
        return c

    @staticmethod
    def batch_day(day: date) -> date:
        """Claims go out on the 3rd of the next month. October's go out 28 days before AS_OF, so are not late."""
        return (day.replace(day=1) + timedelta(32)).replace(day=3)

    # Answers to claims

    def adjudicate(self, x: dict, cut: int = 0, share: int | None = None, other: tuple | None = None) -> dict:
        """The insurer allows `cut` less than the contract. The gap goes into CO-45, or into another reason."""
        allowed = min(x["allowed"], x["charge"]) - cut
        if share is None:
            share = self.rng.choice([0, 1500, 2500, allowed // 5, allowed // 5])
        share = min(share, allowed)
        adjustments = []
        contractual = x["charge"] - allowed - (cut if other else 0)
        if contractual:
            adjustments.append(("CO", "45", contractual))
        if other:
            adjustments.append((*other, cut))
        if share:
            adjustments.append(("PR", {1500: "3", 2500: "3", allowed // 5: "2"}.get(share, "1"), share))
        return dict(line=x, charge=x["charge"], paid=allowed - share, adjustments=adjustments, share=share)

    def deny(self, x: dict, reason: tuple = ("CO", "16")) -> dict:
        share = x["charge"] if reason[0] == "PR" else 0
        return dict(line=x, charge=x["charge"], paid=0, adjustments=[(*reason, x["charge"])], share=share)

    def answer(self, c: dict, parts: list[dict], after: int = 0, status: str = "1", icn: str | None = None, **k) -> dict:
        """Put an answer to a claim into one of the insurer's payments."""
        if icn is None:
            self.icn += 1
            icn = f"{c['payer']}{self.icn:07d}"
        a = dict(number=c["number"], status=status, icn=icn, parts=parts, refs=c["refs"]) | k
        self.payments.setdefault((c["payer"], self.pay_day(c, after), k.get("group", "")), []).append(a)
        return a

    @staticmethod
    def pay_day(c: dict, after: int) -> date:
        return c["sent"] + timedelta(14 + 7 * after)

    def reverse(self, c: dict, a: dict, after: int) -> None:
        parts = [dict(line=p["line"], charge=-p["charge"], paid=-p["paid"], share=0,
                      adjustments=[(g, r, -v) for g, r, v in p["adjustments"]]) for p in a["parts"]]  # fmt: skip
        self.answer(c, parts, after, "22", a["icn"])

    def expect(self, kind: str, claim: str | None, line: int | None = None, amount: int = 0, file: str | None = None):
        self.answers.append(dict(kind=kind, claim=claim, line=str(line) if line else None, file=file, amount=amount))

    def expect_paid(self, c: dict, but: int | None = None) -> None:
        for i in range(1, len(c["lines"]) + 1):
            if i != but:
                self.expect("paid_as_agreed", c["number"], i)

    def pay_right(self, c: dict, after: int = 0) -> dict:
        return self.answer(c, [self.adjudicate(x) for x in c["lines"]], after)

    # One claim of each kind

    def plant(self, kind: str) -> None:
        rng = self.rng
        late = dict(last_month=9)  # sent early enough to be overdue if never answered
        if kind == "correct":
            c = self.claim()
            self.pay_right(c)
            self.expect_paid(c)
        elif kind in ("underpaid", "underpaid_other_reason", "old_rate", "units_cut", "overpaid", "denied", "denied_patient",
                      "deductible", "billed_below", "zero_charge"):  # fmt: skip
            c = self.claim()
            at = rng.randrange(len(c["lines"]))
            self.answer(c, [
                self.one_line(kind, c, x) if i == at else self.adjudicate(x) for i, x in enumerate(c["lines"])
            ], status="4" if kind == "denied" and len(c["lines"]) == 1 and rng.random() < 0.3 else "1")  # fmt: skip
            self.expect_paid(c, but=at + 1)
            found, amount = self.found
            self.expect(found, c["number"], at + 1, amount)
        elif kind in ("split", "split_missing"):
            c = self.claim(lines=3, **late)
            self.answer(c, [self.adjudicate(x) for x in c["lines"][:2]])
            if kind == "split":
                self.answer(c, [self.adjudicate(c["lines"][2])], after=1)
                self.expect_paid(c)
            else:
                self.expect_paid(c, but=3)
                self.expect("no_response", c["number"], 3, c["lines"][2]["charge"])
        elif kind in ("reversed", "reversed_still_short"):
            c = self.claim(lines=rng.choice([1, 2]), last_month=9)
            rest = [self.adjudicate(x) for x in c["lines"][1:]]
            x = c["lines"][0]
            cut = x["allowed"] // 3
            first = self.answer(c, [self.adjudicate(x, cut), *rest])
            self.reverse(c, first, after=3)
            still = cut // 2 if kind == "reversed_still_short" else 0
            self.answer(c, [self.adjudicate(x, still), *rest], after=3)
            self.expect_paid(c, but=1 if still else None)
            if still:
                self.expect("underpaid", c["number"], 1, still)
        elif kind == "paid_twice":
            c = self.claim(lines=1, **late)
            part = self.adjudicate(c["lines"][0], share=0)
            self.answer(c, [part])
            self.answer(c, [part], after=2)
            self.expect("overpaid", c["number"], 1, part["paid"])
        elif kind == "no_response":
            c = self.claim(**late)
            for i, x in enumerate(c["lines"], 1):
                self.expect("no_response", c["number"], i, x["charge"])
        elif kind == "not_balanced":
            c = self.claim(lines=1)
            part = self.adjudicate(c["lines"][0], share=0)
            group, reason, amount = part["adjustments"][0]
            part["adjustments"][0] = (group, reason, amount - 700)
            self.answer(c, [part])
            self.expect("not_balanced", c["number"])
        elif kind == "no_line_numbers":
            c = self.claim(lines=3, refs=False)
            a = self.pay_right(c)
            rng.shuffle(a["parts"])
            self.expect_paid(c)
        elif kind == "identical_lines":
            c = self.claim(lines=1, refs=False)
            c["lines"] *= 2
            self.answer(c, [self.adjudicate(c["lines"][0]), self.deny(c["lines"][1], ("CO", "97"))])
            self.expect("unclear", c["number"])
        elif kind == "code_changed":
            c = self.claim(lines=1)
            part = self.adjudicate(c["lines"][0])
            part["line"] = dict(part["line"], code="X1001" if part["line"]["code"] != "X1001" else "X1002")
            self.answer(c, [part])
            self.expect("unclear", c["number"])
        elif kind == "wrong_payer":
            c = self.claim()
            self.pay_right(dict(c, payer="CAS" if c["payer"] == "MER" else "MER"))
            self.expect("unclear", c["number"])
        elif kind == "no_rate":
            c = self.claim(lines=1)
            c["lines"][0]["code"] = "X9001"
            c["lines"][0]["modifiers"] = []
            self.pay_right(c)
            self.expect("no_rate", c["number"], 1, c["lines"][0]["charge"])
        elif kind in ("replaced_new", "replaced_same", "replaced_both_paid"):
            c = self.claim(lines=2, last_month=7)
            if kind == "replaced_both_paid":
                first = self.pay_right(c)
                kept = sum(p["paid"] for p in first["parts"])  # zero if the patient owed everything
                self.expect("overpaid" if kept else "replaced", c["number"], None, kept)
            else:
                first = self.answer(c, [self.deny(x) for x in c["lines"]])
                self.expect("replaced", c["number"])
            new = dict(c, frequency="7", replaces=first["icn"], sent=self.batch_day(c["sent"]))
            if kind != "replaced_same":
                self.n += 1
                new["number"] = f"{self.style['prefix']}{self.n:05d}"
            self.claims.append(new)
            self.pay_right(new)
            self.expect_paid(new)
        elif kind == "lost_reversal":
            c = self.claim(lines=1, **late)
            never_seen = dict(parts=[self.adjudicate(c["lines"][0], c["lines"][0]["allowed"] // 4)], icn="LOST1")
            self.reverse(c, never_seen, after=1)
            self.pay_right(c, after=1)
            self.expect("unclear", c["number"])
        elif kind == "second_insurer":
            c = self.claim(second=True)
            self.pay_right(c)
            self.expect("unclear", c["number"])
        elif kind == "in_conflict":
            c = self.claim(lines=1, payer="MER", sent=date(2026, 6, 3))
            c["lines"] = [self.line("MER", date(2026, 5, 11))]
            self.answer(c, [self.adjudicate(c["lines"][0])], group="conflict")
            self.expect("unclear", c["number"])
        else:
            raise ValueError(kind)

    def one_line(self, kind: str, c: dict, x: dict) -> dict:
        """An answer for one line, with what should be found kept in self.found."""
        rng, contract = self.rng, x["allowed"]
        self.found = ("paid_as_agreed", 0)
        if kind == "underpaid":
            cut = max(1, rng.choice([contract // 20, contract // 10, contract // 4, contract // 2, 1]))
            self.found = ("underpaid", cut)
            return self.adjudicate(x, cut)
        if kind == "underpaid_other_reason":
            cut = max(1, contract // 50)
            self.found = ("underpaid", cut)
            return self.adjudicate(x, cut, other=("CO", "253"))
        if kind == "old_rate":  # the insurer uses the rate from the wrong side of the change date
            [other] = [r["cents"] for r in self.rates if (r["payer_id"], r["code"], r["modifier"])
                       == (c["payer"], x["code"], x["priced"])
                       and not r["start"] <= x["day"].isoformat() <= r["end"]]  # fmt: skip
            cut = contract - min(other * x["units"], x["charge"])
            self.found = ("underpaid", cut) if cut > 0 else ("overpaid", -cut)
            return self.adjudicate(x, cut)
        if kind == "units_cut":
            x.update(self.line(c["payer"], x["day"], "X5001"))
            cut = x["allowed"] // x["units"]
            self.found = ("underpaid", cut)
            return self.adjudicate(x, cut)
        if kind == "overpaid":
            cut = -max(1, (x["charge"] - contract) // 3)
            self.found = ("overpaid", -cut)
            return self.adjudicate(x, cut)
        if kind == "denied":
            self.found = ("denied", x["charge"])
            return self.deny(x, rng.choice([("CO", "16"), ("CO", "29"), ("CO", "197")]))
        if kind == "denied_patient":
            self.found = ("denied", x["charge"])
            return self.deny(x, ("PR", "204"))
        if kind == "deductible":
            return self.adjudicate(x, share=contract)
        if kind == "billed_below":
            x["charge"] = contract * 4 // 5
            return self.adjudicate(x)
        x.update(charge=0, allowed=0, modifiers=[])  # zero_charge: a reporting-only line
        return dict(line=x, charge=0, paid=0, adjustments=[], share=0)

    # Files

    def write_x12(self, path: Path, kind: str, day: date, control: int, body: list[list[str]]) -> str:
        sep, sub, end = self.style["separators"]
        rows = [
            ["ISA", "00", " " * 10, "00", " " * 10, "ZZ", f"{'SENDER':15}", "ZZ", f"{'RECEIVER':15}", f"{day:%y%m%d}",
             "0900", "^", "00501", f"{control:09d}", "0", "T", sub],
            ["GS", "HC" if kind == "837" else "HP", "SENDER", "RECEIVER", ymd(day), "0900", str(control), "X",
             "005010X222A1" if kind == "837" else "005010X221A1"],
            ["ST", kind, "0001"], *body, ["SE", str(len(body) + 2), "0001"],
            ["GE", "1", str(control)], ["IEA", "1", f"{control:09d}"],
        ]  # fmt: skip
        text = "".join(sep.join(r).rstrip(sep if r[0] != "ISA" else "") + end + self.style["newline"] for r in rows)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path.name

    def claim_body(self, day: date, claims: list[dict]) -> list[list[str]]:
        sub = self.style["separators"][1]
        body = [["BHT", "0019", "00", "B1", ymd(day), "0900", "CH"], ["HL", "1", "", "20", "1"],
                ["NM1", "85", "2", CLINIC, "", "", "", "", "XX", "0000000000"]]  # fmt: skip
        for i, c in enumerate(claims, 2):
            body += [["HL", str(i), "1", "22", "0"], ["SBR", "P", "18", "", "", "", "", "", "", "CI"],
                     ["NM1", "IL", "1", *c["patient"], "", "", "", "MI", f"T{i:05d}"],
                     ["NM1", "PR", "2", PAYERS[c["payer"]], "", "", "", "", "PI", c["payer"]]]  # fmt: skip
            total = sum(x["charge"] for x in c["lines"])
            place = sub.join(["11", "B", c["frequency"]])
            body.append(["CLM", c["number"], x12_money(total), "", "", place, "Y", "A", "Y", "Y"])
            if c["replaces"]:
                body.append(["REF", "F8", c["replaces"]])
            body.append(["HI", sub.join(["ABK", "Z000"])])
            if c.get("second"):
                body.append(["SBR", "S", "18", "", "", "", "", "", "", "CI"])
                body.append(["NM1", "PR", "2", "OTHER PLAN", "", "", "", "", "PI", "OTH"])
            for n, x in enumerate(c["lines"], 1):
                body += [["LX", str(n)],
                         ["SV1", sub.join(["HC", x["code"], *x["modifiers"]]), x12_money(x["charge"]), "UN", str(x["units"]),
                          "", "", "1"],
                         ["DTP", "472", "D8", ymd(x["day"])]]  # fmt: skip
                if c["refs"]:
                    body.append(["REF", "6R", f"{c['number']}-{n}"])
        return body

    def payment_body(self, payer: str, day: date, trace: str, answers: list[dict], withheld: int = 0, wrong: int = 0):
        sub = self.style["separators"][1]
        total = sum(p["paid"] for a in answers for p in a["parts"]) - withheld + wrong
        body = [["BPR", "I", x12_money(total), "C", "ACH", *[""] * 11, ymd(day)], ["TRN", "1", trace, "1000000000"],
                ["N1", "PR", PAYERS[payer], "XV", payer], ["N1", "PE", CLINIC, "XX", "0000000000"], ["LX", "1"]]  # fmt: skip
        numbers = {c["number"]: c["lines"] for c in self.claims}
        for a in answers:
            charge, paid, share = (sum(p[k] for p in a["parts"]) for k in ("charge", "paid", "share"))
            owed = x12_money(share) if share else ""
            body.append(["CLP", a["number"], a["status"], x12_money(charge), x12_money(paid), owed, "12", a["icn"]])
            for p in a["parts"]:
                x = p["line"]
                service = sub.join(["HC", x["code"], *x["modifiers"]])
                body.append(["SVC", service, x12_money(p["charge"]), x12_money(p["paid"]), "", str(x["units"])])
                body.append(["DTM", "472", ymd(x["day"])])
                groups: dict[str, list[str]] = {}
                for group, reason, amount in p["adjustments"]:
                    cas = groups.setdefault(group, [])
                    cas += [reason, x12_money(amount), ""]
                body += [["CAS", g, *cas] for g, cas in groups.items()]
                if a["refs"]:
                    n = next((i for i, y in enumerate(numbers[a["number"]], 1) if y["day"] == x["day"]
                              and y["charge"] == abs(p["charge"]) and y["modifiers"] == x["modifiers"]
                              and (y["code"] == x["code"] or len(a["parts"]) == 1)), 1)  # fmt: skip
                    body.append(["REF", "6R", f"{a['number']}-{n}"])
        if withheld:
            body.append(["PLB", "0000000000", "20261231", sub.join(["WO", "OLD1"]), x12_money(withheld)])
        return body, total

    def write(self, out: Path) -> None:
        for name in ("claims", "payments"):
            (out / name).mkdir(parents=True)
        batches: dict[date, list[dict]] = {}
        for c in self.claims:
            batches.setdefault(c["sent"], []).append(c)
        for i, (day, claims) in enumerate(sorted(batches.items()), 1):
            self.write_x12(out / "claims" / f"{day}.837", "837", day, i, self.claim_body(day, claims))

        orphan = dict(number="NOTOURS1", status="1", icn="MER9999999", refs=False, parts=[
            self.adjudicate(self.line("MER", date(2026, 3, 4), "X1002"), share=0)])  # fmt: skip
        self.expect("no_claim", "NOTOURS1", None, orphan["parts"][0]["paid"])
        ordinary = [k for k in sorted(self.payments) if not k[2]]
        self.payments[ordinary[3]].append(orphan)
        withheld, wrong, twice = ordinary[5], ordinary[8], ordinary[6]
        for i, key in enumerate(sorted(self.payments), 1):
            payer, day, group = key
            answers, trace, stem = self.payments[key], f"EFT{i:05d}", f"{day}-{payer}{'-' + group if group else ''}"
            changes = (4500 if key == withheld else 0, 1000 if key == wrong else 0)
            body, total = self.payment_body(payer, day, trace, answers, *changes)
            path = out / "payments" / f"{stem}.835"
            self.write_x12(path, "835", day, i, body)
            if key == wrong:
                self.expect("not_balanced", None, None, 1000, path.name)
            if key == twice:
                copy = out / "payments" / f"{stem}-resent.835"
                self.write_x12(copy, "835", day, 900 + i, body)  # a new envelope around the same payment
                self.expect("duplicate_file", None, None, total, copy.name)
            if group:
                answers[0]["parts"][0]["adjustments"].append(("CO", "253", 100))
                answers[0]["parts"][0]["paid"] -= 100
                other, other_total = self.payment_body(payer, day, trace, answers)
                copy = out / "payments" / f"{stem}-other.835"
                self.write_x12(copy, "835", day, 900 + i, other)
                self.expect("unclear", None, None, total, path.name)
                self.expect("unclear", None, None, other_total, copy.name)

        def save(name: str, data) -> None:
            (out / name).write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8", newline="\n")

        save("contracts.json", self.rates)
        save("answers.json", dict(as_of=AS_OF.isoformat(), findings=self.answers))
        files = sorted(p for p in out.rglob("*") if p.is_file())
        save("HASHES.json", {p.relative_to(out).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files})


def make(out: Path, seed: int, claims: int, style: dict) -> World:
    w = World(seed, claims, style)
    kinds = [k for k, n in PLAN.items() for _ in range(n)] + ["waiting"] * 4
    kinds += ["correct"] * (claims - len(kinds))
    w.rng.shuffle(kinds)
    for kind in kinds:
        if kind == "waiting":  # sent 28 days before AS_OF
            c = w.claim(first_month=10)
            for i, x in enumerate(c["lines"], 1):
                w.expect("waiting", c["number"], i, x["charge"])
        else:
            w.plant(kind)
    w.write(out)
    return w


# The locked files use separators and claim numbers that the development files never do.
SETS = {
    "dev": (1000, 200, dict(separators="*:~", newline="\n", prefix="D")),
    "locked": (90000, 200, dict(separators="|>\n", newline="", prefix="LK-")),
}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("set", choices=list(SETS))
    chosen = ap.parse_args().set
    if (HERE / chosen).exists():
        raise SystemExit(f"{HERE / chosen} already exists. The locked set must not change; delete dev to make it again.")
    made = make(HERE / chosen, *SETS[chosen])
    print(f"{chosen}: {len(made.claims)} claims, {len(made.answers)} expected findings")
