"""Shared shapes. Money is always whole cents (int), never a float."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

RowType = Literal[
    "section",  # heading that opens or continues a section
    "charge",
    "refund",
    "discount",
    "tax",
    "subtotal",  # printed total of one section
    "carried",  # carried forward / brought forward running total
    "summary_heading",  # heading of the bill-level summary
    "summary",  # summary line that repeats a section total
    "grand_total",
]
COUNTED = {"charge", "refund", "discount", "tax"}
MONEY = re.compile(r"^\d{1,3}(,\d{3})*\.\d{2}$|^\d+\.\d{2}$")


def parse_cents(text: str) -> int:
    """'1,234.50' -> 123450. Understands (12.00), -12.00, 12.00- and 12.00 CR as negative."""
    s = text.strip().replace("$", "").replace("\u2212", "-").strip()
    negative = False
    if s.upper().endswith("CR"):
        negative, s = True, s[:-2].strip()
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1].strip()
    if s.startswith("-") or s.endswith("-"):
        negative, s = True, s.strip("-").strip()
    if not MONEY.match(s):
        raise ValueError(f"not a money amount: {text!r}")
    cents = int(s.replace(",", "").replace(".", ""))
    return -cents if negative else cents


def money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) // 100:,}.{abs(cents) % 100:02d}"


class ReadRow(BaseModel):
    """One printed row exactly as a reader reports it. Amounts stay as printed text."""

    model_config = ConfigDict(extra="forbid")
    t: RowType
    d: str = ""  # description or heading text
    n: str | None = None  # printed line number, if the bill has them
    q: int | None = None
    u: str | None = None
    a: str | None = None
    x: Literal["bottom", "top"] | None = None  # row split across a page break


class ReadPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: int
    rows: list[ReadRow]


class ReadPages(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pages: list[ReadPage]


class LeadSection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    first_page: int
    last_page: int
    total: str


class LeadReport(BaseModel):
    """The lead's own reading of the bill's structure and printed totals."""

    model_config = ConfigDict(extra="forbid")
    sections: list[LeadSection]
    grand_total: str
    grand_total_page: int


class Row(BaseModel):
    """A row after amounts are parsed, sections assigned and split rows joined."""

    type: RowType
    pages: list[int]
    pos: int  # position on its first page, starting at 1
    section: str | None = None
    description: str = ""
    line_no: str | None = None
    qty: int | None = None
    unit_cents: int | None = None
    amount_cents: int | None = None


class Problem(BaseModel):
    kind: str
    pages: list[int]
    reason: str


class Verdict(BaseModel):
    outcome: Literal["accept", "review"]
    reason: str
    problems: list[Problem]
    rows: list[Row]
    computed_cents: int
    printed_cents: int | None
