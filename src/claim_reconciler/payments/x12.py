"""Splits an X12 file into numbered segments and checks its envelope. Knows nothing about claims."""

import re
from dataclasses import dataclass
from datetime import date, datetime

AMOUNT = re.compile(r"^-?(\d+(\.\d{0,2})?|\.\d{1,2})$")


class BadFile(ValueError):
    """The file cannot be trusted, so none of it is used."""


@dataclass(frozen=True)
class Segment:
    n: int  # position in the file, starting at 1 with ISA
    elements: tuple[str, ...]
    component: str  # separator inside an element

    @property
    def id(self) -> str:
        return self.elements[0]

    def get(self, i: int) -> str:
        """Element i as X12 numbers them: get(2) of CLM is CLM02. Missing trailing elements are empty."""
        return self.elements[i].strip() if i < len(self.elements) else ""

    def parts(self, i: int) -> list[str]:
        return self.get(i).split(self.component)

    def need(self, i: int) -> str:
        if not (value := self.get(i)):
            raise BadFile(f"segment {self.n}: {self.id}{i:02d} is missing")
        return value

    def cents(self, i: int) -> int:
        """X12 amounts may be written 1000, 1000.5 or -1000.50."""
        text = self.need(i)
        if not AMOUNT.match(text):
            raise BadFile(f"segment {self.n}: {self.id}{i:02d} is not an amount: {text!r}")
        whole, _, part = text.lstrip("-").partition(".")
        cents = int(whole or 0) * 100 + int(part.ljust(2, "0"))
        return -cents if text.startswith("-") else cents

    def day(self, i: int) -> date:
        text = self.need(i)
        try:
            if len(text) != 8:
                raise ValueError
            return datetime.strptime(text, "%Y%m%d").date()
        except ValueError:
            raise BadFile(f"segment {self.n}: {self.id}{i:02d} is not a date: {text!r}") from None


@dataclass(frozen=True)
class Transaction:
    kind: str  # 837 or 835
    segments: tuple[Segment, ...]  # between ST and SE, without them

    @property
    def content(self) -> tuple:
        """What the transaction says, whatever separators and control numbers it was sent with."""
        return tuple(tuple(tuple(s.parts(i)) for i in range(len(s.elements))) for s in self.segments)


def split(text: str) -> list[Segment]:
    text = text.lstrip("\ufeff\r\n ")
    if not text.startswith("ISA") or len(text) < 106:
        raise BadFile("the file does not start with a complete ISA header")
    separator, component, end = text[3], text[104], text[105]
    if text[:105].count(separator) != 16 or len({separator, component, end}) != 3 or end.isalnum():
        raise BadFile("the ISA header is not the standard length")
    *whole, rest = text.split(end)
    if rest.strip():
        raise BadFile("the file is cut off in the middle of a segment")
    raw = [t for s in whole if (t := s.strip("\r\n"))]
    return [Segment(n, tuple(s.split(separator)), component) for n, s in enumerate(raw, 1)]


def transactions(text: str) -> list[Transaction]:
    """The transactions in a file. Raises BadFile if any envelope count or control number is wrong."""
    found: list[Transaction] = []
    isa = gs = st = None
    groups = sets = 0
    body: list[Segment] = []

    def expect(ok: bool, s: Segment, what: str) -> None:
        if not ok:
            raise BadFile(f"segment {s.n}: {what}")

    def count(s: Segment, actual: int, opened: Segment, control: int) -> None:
        expect(s.get(1).isdecimal() and int(s.get(1)) == actual, s, f"{s.id} says {s.get(1)!r} but {actual} were found")
        expect(s.get(2) == opened.get(control), s, f"{s.id} does not match the {opened.id} it closes")

    closed = False
    for s in split(text):
        expect(not closed, s, "there is data after the end of the file")
        match s.id:
            case "ISA":
                expect(isa is None, s, "a second ISA header was found")
                isa = s
            case "GS":
                expect(gs is None, s, "GS is out of place")
                gs, sets, groups = s, 0, groups + 1
            case "ST":
                expect(gs is not None and st is None, s, "ST is out of place")
                expect(s.get(1) in ("837", "835"), s, f"transaction type {s.get(1)!r} is not supported")
                st, body, sets = s, [], sets + 1
            case "SE":
                expect(st is not None, s, "SE is out of place")
                count(s, len(body) + 2, st, 2)
                found.append(Transaction(st.get(1), tuple(body)))
                st = None
            case "GE":
                expect(gs is not None and st is None, s, "GE is out of place")
                count(s, sets, gs, 6)
                gs = None
            case "IEA":
                expect(gs is None, s, "IEA is out of place")
                count(s, groups, isa, 13)
                closed = True
            case _:
                expect(st is not None, s, f"{s.id} is outside a transaction")
                body.append(s)
    if not closed:
        raise BadFile("the file ends before its IEA trailer")
    return found
