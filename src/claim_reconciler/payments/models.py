"""Shapes for claims, payments and findings. Money is always whole cents."""

from datetime import date
from typing import Literal

from pydantic import BaseModel

FindingKind = Literal[
    "paid_as_agreed",
    "underpaid",
    "overpaid",
    "denied",
    "waiting",  # no answer yet, but not late
    "no_response",
    "replaced",  # closed by a replacement claim
    "no_claim",
    "duplicate_file",
    "not_balanced",
    "no_rate",
    "unclear",
]
PATIENT_REASONS = {"1", "2", "3"}  # deductible, coinsurance, copay


class ClaimLine(BaseModel):
    no: str  # LX number
    ref: str  # line number the insurer should send back
    code: str
    modifiers: list[str]
    charge: int
    units: int
    day: date
    segments: list[int]


class Claim(BaseModel):
    file: str
    number: str
    charge: int
    frequency: str  # 1 original, 7 replacement
    replaces: str | None = None  # the insurer's number for the claim being replaced
    payer_id: str
    payer: str
    provider: str
    patient: str
    diagnoses: list[str] = []
    sent: date
    lines: list[ClaimLine] = []
    segments: list[int]
    trouble: str | None = None  # why this claim is outside what the engine supports


class Adjustment(BaseModel):
    group: str  # CO contractual, PR patient, OA other, PI insurer
    reason: str
    amount: int

    @property
    def label(self) -> str:
        return f"{self.group}-{self.reason}"

    @property
    def is_patient_share(self) -> bool:
        return self.group == "PR" and self.reason in PATIENT_REASONS


class LinePayment(BaseModel):
    ref: str | None = None
    code: str
    modifiers: list[str]
    charge: int
    paid: int
    day: date | None = None
    adjustments: list[Adjustment] = []
    segments: list[int]

    @property
    def patient_share(self) -> int:
        return sum(a.amount for a in self.adjustments if a.is_patient_share)


class ClaimPayment(BaseModel):
    number: str
    status: str
    charge: int
    paid: int
    patient: int
    payer_number: str
    adjustments: list[Adjustment] = []  # claim level only
    lines: list[LinePayment] = []
    segments: list[int]

    @property
    def is_reversal(self) -> bool:
        return self.status == "22"

    @property
    def all_segments(self) -> list[int]:
        return self.segments + [n for x in self.lines for n in x.segments]


class PaymentAdjustment(BaseModel):
    """Money added to or taken from the whole payment (PLB). A positive amount lowers the payment."""

    reason: str
    reference: str
    amount: int
    segment: int


class Payment(BaseModel):
    file: str
    payer_id: str
    payer: str
    trace: str  # check or EFT number
    day: date
    total: int
    claims: list[ClaimPayment] = []
    adjustments: list[PaymentAdjustment] = []
    segments: list[int]
    content: tuple


class Evidence(BaseModel):
    file: str
    segments: list[int]


class Finding(BaseModel):
    kind: FindingKind
    claim: str | None = None
    line: str | None = None
    file: str | None = None  # for findings about a whole file
    amount: int = 0
    expected: int | None = None  # allowed under the contract
    actual: int | None = None  # allowed by the insurer
    reason: str
    evidence: list[Evidence] = []
