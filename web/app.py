"""Demo site. Shows saved runs and lets a visitor damage one. Never calls a model, accepts no uploads."""

import json
from functools import cache
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from claim_reconciler.models import COUNTED, LeadReport, ReadPage, Verdict, money
from claim_reconciler.reconcile import reconcile

HERE = Path(__file__).parent
app = FastAPI(title="Claim Reconciler demo", docs_url=None, redoc_url=None, openapi_url=None)


class Edit(BaseModel):
    page: int
    row: int = Field(ge=0)
    action: Literal["amount", "delete"]
    value: str = Field(default="", max_length=20)


class Edits(BaseModel):
    edits: list[Edit] = Field(max_length=50)


@cache
def examples() -> dict[str, dict]:
    files = sorted((HERE / "examples").glob("*/example.json"))
    return {f.parent.name: json.loads(f.read_text(encoding="utf-8")) for f in files}


def find(bill: str) -> dict:
    if bill not in examples():
        raise HTTPException(404, "No such example")
    return examples()[bill]


def check(example: dict, edits: list[Edit]) -> Verdict:
    pages = {p["page"]: ReadPage.model_validate(p) for p in example["pages"]}
    dropped = set()
    for e in edits:
        if e.page not in pages or e.row >= len(pages[e.page].rows):
            raise HTTPException(422, "No such row")
        if e.action == "delete":
            dropped.add((e.page, e.row))
        else:
            pages[e.page].rows[e.row].a = e.value
    for n, page in pages.items():
        page.rows = [r for i, r in enumerate(page.rows) if (n, i) not in dropped]
    lead = LeadReport.model_validate(example["lead"]) if example["lead"] else None
    return reconcile(list(pages.values()), lead)


def brief(v: Verdict) -> dict:
    return {
        "outcome": v.outcome,
        "reason": v.reason,
        "problems": [{"reason": p.reason, "pages": p.pages} for p in v.problems],
        "items": sum(r.type in COUNTED for r in v.rows),
        "computed": money(v.computed_cents),
        "printed": None if v.printed_cents is None else money(v.printed_cents),
        "difference": None if v.printed_cents is None else money(v.printed_cents - v.computed_cents),
    }


@app.get("/api/examples")
def list_examples() -> list[dict]:
    keys = ("bill", "page_count", "noisy", "outcome")
    return [{k: e[k] for k in keys} for e in examples().values()]


@app.get("/api/examples/{bill}")
def get_example(bill: str) -> dict:
    e = find(bill)
    return {k: v for k, v in e.items() if k != "lead"} | {"verdict": brief(check(e, []))}


@app.post("/api/examples/{bill}/check")
def check_edits(bill: str, body: Edits) -> dict:
    return brief(check(find(bill), body.edits))


@app.get("/api/examples/{bill}/pages/{page}.jpg")
def page_image(bill: str, page: int) -> FileResponse:
    if not 1 <= page <= find(bill)["page_count"]:
        raise HTTPException(404, "No such page")
    path = HERE / "examples" / bill / f"{page}.jpg"
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


app.mount("/", StaticFiles(directory=HERE / "static", html=True))
