"""The demo site plus live uploads, for use on your own computer.

    uv run uvicorn web.local:app

An uploaded bill is read by Claude through the Claude Code sign-in on this computer. The public site runs
web.app, which takes one page at a time and has it read by a free model on Groq.
"""

import io
import json
import threading
import uuid
from pathlib import Path

import pymupdf
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from PIL import Image, ImageOps, UnidentifiedImageError

from claim_reconciler.claude_client import AllowanceUsedUp, FailedRead
from claim_reconciler.pipeline import run_bill

from .app import ADDED, body_up_to, own_site_only
from .app import app as site

UPLOADS = Path(__file__).parent.parent / "runs" / "uploads"
MAX_BYTES, MAX_PAGES, MAX_PIXELS = 15_000_000, 10, 50_000_000
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
jobs: dict[str, dict] = {}
busy = threading.Lock()


def to_pdf(data: bytes) -> bytes:
    """A PDF is passed on. A photo or scan is turned upright and placed on one letter-width page."""
    if data[:1024].lstrip().startswith(b"%PDF"):
        try:
            with pymupdf.open(stream=data, filetype="pdf") as doc:
                count = 0 if doc.needs_pass else doc.page_count
        except Exception as e:
            raise HTTPException(422, "This PDF could not be opened.") from e
        if count == 0:
            raise HTTPException(422, "This PDF is empty or needs a password.")
        if count > MAX_PAGES:
            raise HTTPException(422, f"This PDF has {count} pages. The limit here is {MAX_PAGES}.")
        return data
    try:
        image = Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"])
        if image.width * image.height > MAX_PIXELS:
            raise HTTPException(422, "This image is too large.")
        image = ImageOps.exif_transpose(image)
        flat = Image.new("RGB", image.size, "white")
        rgba = image.convert("RGBA")
        flat.paste(rgba, mask=rgba.getchannel("A"))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise HTTPException(422, "Use a PDF, PNG, JPG or WebP file.") from e
    out = io.BytesIO()
    flat.save(out, "JPEG", quality=92)
    with pymupdf.open() as doc:
        page = doc.new_page(width=612, height=612 * flat.height / flat.width)
        page.insert_image(page.rect, stream=out.getvalue())
        return doc.tobytes()


def calls(folder: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in (folder / "pipeline" / "bill" / "steps").glob("*.json")]


def read(job_id: str) -> None:
    job, folder = jobs[job_id], UPLOADS / job_id
    try:
        verdict = run_bill(folder / "bill.pdf", False, folder)
        done = calls(folder)
        reading = json.loads((folder / "pipeline" / "bill" / "reading.json").read_text(encoding="utf-8"))
        again = {p["page"] for c in done if c["name"].startswith("reread") for p in c["output"]["pages"]}
        ADDED[job_id] = (
            reading | {"bill": job_id, "page_count": job["pages"], "noisy": False, "outcome": verdict.outcome,
                       "uploaded": True, "first_row": None, "row_step": None, "reread": sorted(again)},
            folder,
        )  # fmt: skip
        job["state"] = "done"
    except AllowanceUsedUp:
        job |= {"state": "failed", "error": "The Claude allowance is used up for now. Try again after it resets."}
    except FailedRead as e:
        job |= {"state": "failed", "error": f"The AI could not read this bill: {e}"}
    except Exception as e:
        job |= {"state": "failed", "error": f"Something went wrong: {e}"}
        raise
    finally:
        busy.release()


@app.get("/api/mode")
def mode() -> dict:
    return {"upload": "full"}


@app.post("/api/uploads")
async def upload(request: Request) -> dict:
    own_site_only(request)
    pdf = to_pdf(await body_up_to(request, MAX_BYTES))
    if not busy.acquire(blocking=False):
        raise HTTPException(409, "Another bill is being read. Wait for it to finish.")
    try:
        job_id = f"upload-{uuid.uuid4().hex[:12]}"
        folder = UPLOADS / job_id
        folder.mkdir(parents=True)
        (folder / "bill.pdf").write_bytes(pdf)
        with pymupdf.open(folder / "bill.pdf") as doc:
            for n, page in enumerate(doc, 1):
                page.get_pixmap(dpi=130).save(folder / f"{n}.jpg", jpg_quality=80)
            jobs[job_id] = {"state": "reading", "pages": doc.page_count, "error": ""}
        threading.Thread(target=read, args=(job_id,), daemon=True).start()
    except BaseException:
        busy.release()
        raise
    return {"id": job_id, "pages": jobs[job_id]["pages"]}


@app.get("/api/uploads/{job_id}")
def progress(job_id: str) -> dict:
    if job_id not in jobs:
        raise HTTPException(404, "No such upload")
    done = calls(UPLOADS / job_id)
    first = {p["page"]: len(p.get("rows", [])) for c in done if c["name"].startswith("read-") for p in c["output"]["pages"]}
    return jobs[job_id] | {
        "totals_found": any(c["name"] == "lead" for c in done),
        "pages_read": len(first),
        "lines": sum(first.values()),
        "reread": sorted({p["page"] for c in done if c["name"].startswith("reread") for p in c["output"]["pages"]}),
    }


@app.get("/api/uploads/{job_id}/{page}.jpg")
def preview(job_id: str, page: int) -> FileResponse:
    if job_id not in jobs or not 1 <= page <= jobs[job_id]["pages"]:
        raise HTTPException(404, "No such page")
    return FileResponse(UPLOADS / job_id / f"{page}.jpg")


app.mount("/", site)
