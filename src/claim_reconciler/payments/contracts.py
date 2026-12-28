"""Contract rates: what each insurer agreed to allow for a service on a given day."""

import json
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from .models import ClaimLine


class Rate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payer_id: str
    code: str
    modifier: str = ""
    cents: int = Field(ge=0)  # per unit
    start: date
    end: date  # last day the rate applies


class Contracts:
    def __init__(self, rates: list[Rate]):
        self.rates: dict[tuple[str, str], list[Rate]] = {}
        for r in sorted(rates, key=lambda r: r.start):
            known = self.rates.setdefault((r.payer_id, r.code), [])
            if r.end < r.start:
                raise ValueError(f"The rate for {r.payer_id} {r.code} ends before it starts.")
            if any(k.modifier == r.modifier and r.start <= k.end for k in known):
                raise ValueError(f"Two rates for {r.payer_id} {r.code} {r.modifier} overlap on {r.start}.")
            known.append(r)

    @classmethod
    def load(cls, path: Path) -> "Contracts":
        return cls([Rate.model_validate(r) for r in json.loads(path.read_text(encoding="utf-8"))])

    def find(self, payer_id: str, line: ClaimLine) -> Rate | None:
        """The rate on the service date. A modifier changes the price only if the contract prices it."""
        rates = self.rates.get((payer_id, line.code), [])
        priced = {r.modifier for r in rates} & set(line.modifiers)
        if len(priced) > 1:
            return None  # the contract does not say how two priced modifiers combine
        modifier = priced.pop() if priced else ""
        return next((r for r in rates if r.modifier == modifier and r.start <= line.day <= r.end), None)
