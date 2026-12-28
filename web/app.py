"""Demo site. Shows saved runs and lets a visitor damage one.

With GROQ_API_KEY set, a visitor can also upload one page, which a free model on Groq reads. The page is not
stored. web/local.py offers longer uploads read by Claude, for use on your own computer.
"""

import json
import os
from functools import cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from claim_reconciler.groq_client import Busy, Unreadable, read_page
from claim_reconciler.models import COUNTED, LeadReport, ReadPage, Verdict, money
from claim_reconciler.reconcile import reconcile

from .payments import router as payments

HERE = Path(__file__).parent
MAX_IMAGE = 3_500_000
app = FastAPI(title="Claim Reconciler demo", docs_url=None, redoc_url=None, openapi_url=None)


ADDED: dict[str, tuple[dict, Path]] = {}  # bills read by web/local.py, with their image folders


class Edit(BaseModel):
    page: int
    row: int = Field(ge=0)
    action: Literal["amount", "delete"]
    value: str = Field(default="", max_length=20)


class Edits(BaseModel):
    edits: list[Edit] = Field(max_length=50)


class OnePage(Edits):
    page: ReadPage


@cache
def examples() -> dict[str, dict]:
    files = sorted((HERE / "examples").glob("*/example.json"))
    return {f.parent.name: json.loads(f.read_text(encoding="utf-8")) for f in files}


def find(bill: str) -> dict:
    if bill in ADDED:
        return ADDED[bill][0]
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


@app.get("/api/mode")
def mode() -> dict:
    return {"upload": "one page" if os.environ.get("GROQ_API_KEY") else ""}


def own_site_only(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin and urlparse(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Uploads are only accepted from this site.")


async def body_up_to(request: Request, limit: int) -> bytes:
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > limit:
            raise HTTPException(413, "This file is too large.")
    return bytes(data)


@app.post("/api/read")
async def read_upload(request: Request, again: bool = False) -> dict:
    """Read one page image. The browser asks a second time, with `again`, if the checks fail."""
    own_site_only(request)
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise HTTPException(404, "Uploads are not switched on.")
    jpeg = await body_up_to(request, MAX_IMAGE)
    if not jpeg.startswith(b"\xff\xd8\xff"):
        raise HTTPException(422, "This file is not a JPEG image.")
    try:
        page = await run_in_threadpool(read_page, jpeg, key, again)
    except Busy as e:
        raise HTTPException(429, "The free AI allowance is used up for now. Please try again later.") from e
    except Unreadable as e:
        raise HTTPException(502, f"The bill could not be read: {e}.") from e
    return {"page": page.model_dump(exclude_defaults=True), "verdict": brief(reconcile([page]))}


@app.post("/api/check")
def check_page(body: OnePage) -> dict:
    """Check a page the browser is holding, with the visitor's changes."""
    if len(body.page.rows) > 500:
        raise HTTPException(422, "Too many rows")
    return brief(check({"pages": [body.page.model_dump()], "lead": None}, body.edits))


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
    folder = ADDED[bill][1] if bill in ADDED else HERE / "examples" / bill
    path = folder / f"{page}.jpg"
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


app.include_router(payments)
app.mount("/", StaticFiles(directory=HERE / "static", html=True))
