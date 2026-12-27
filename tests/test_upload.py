"""Uploads on the local and public sites, with the model replaced."""

import io
import json
import time

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from claim_reconciler import groq_client
from claim_reconciler.models import ReadPage, ReadPages
from claim_reconciler.reconcile import reconcile
from web import local
from web.app import app as public

client = TestClient(local.app)
ROWS = [
    {"t": "charge", "d": "Lab", "q": 2, "u": "10.00", "a": "20.00"},
    {"t": "grand_total", "d": "Total", "a": "20.00"},
]


def png(size=(300, 400)):
    out = io.BytesIO()
    Image.new("RGBA", size).save(out, "PNG")
    return out.getvalue()


def pdf(pages):
    with pymupdf.open() as doc:
        for _ in range(pages):
            doc.new_page()
        return doc.tobytes()


@pytest.fixture
def fake(tmp_path, monkeypatch):
    def run_bill(path, baseline, runs):
        out = runs / "pipeline" / path.stem
        (out / "steps").mkdir(parents=True)
        page = {"page": 1, "rows": ROWS}
        (out / "steps" / "read-001-x.json").write_text(json.dumps({"name": "read-001", "output": {"pages": [page]}}))
        (out / "reading.json").write_text(json.dumps({"pages": [page], "lead": None}))
        return reconcile([ReadPage.model_validate(page)])

    monkeypatch.setattr(local, "UPLOADS", tmp_path)
    monkeypatch.setattr(local, "run_bill", run_bill)


def finish(job):
    for _ in range(100):
        p = client.get(f"/api/uploads/{job}").json()
        if p["state"] != "reading":
            return p
        time.sleep(0.05)
    raise AssertionError("did not finish")


def test_uploaded_image_is_read_and_can_be_checked(fake):
    job = client.post("/api/uploads", content=png()).json()["id"]
    p = finish(job)
    assert (p["state"], p["lines"]) == ("done", 2)
    assert client.get(f"/api/uploads/{job}/1.jpg").status_code == 200
    e = client.get(f"/api/examples/{job}").json()
    assert e["uploaded"] and e["verdict"]["outcome"] == "accept"
    assert client.get(f"/api/examples/{job}/pages/1.jpg").status_code == 200
    r = client.post(f"/api/examples/{job}/check", json={"edits": [{"page": 1, "row": 0, "action": "delete"}]})
    assert r.json()["outcome"] == "review"


def test_a_failed_read_is_reported_and_does_not_block_the_next(fake, monkeypatch):
    good = local.run_bill

    def fail(*args):
        raise local.FailedRead("no reply")

    monkeypatch.setattr(local, "run_bill", fail)
    p = finish(client.post("/api/uploads", content=png()).json()["id"])
    assert p["state"] == "failed" and "no reply" in p["error"]
    monkeypatch.setattr(local, "run_bill", good)
    for _ in range(100):  # the lock is released just after the state changes
        r = client.post("/api/uploads", content=png())
        if r.status_code == 200:
            break
        time.sleep(0.05)
    assert finish(r.json()["id"])["state"] == "done"


@pytest.mark.parametrize("data, status", [
    (b"hello", 422), (b"", 422), (b"%PDF-broken", 422), (pdf(11), 422), (b"\x89PNG\r\n\x1a\n", 422),
])  # fmt: skip
def test_bad_files_are_refused(fake, data, status):
    assert client.post("/api/uploads", content=data).status_code == status


def test_size_limit_and_other_sites(fake, monkeypatch):
    monkeypatch.setattr(local, "MAX_BYTES", 100)
    assert client.post("/api/uploads", content=b"x" * 101).status_code == 413
    assert client.post("/api/uploads", content=png(), headers={"Origin": "https://evil.example"}).status_code == 403


# The public site: one page, read by Groq.
JPEG = b"\xff\xd8\xff rest of the image"
site = TestClient(public)


def reply(rows, finish="stop"):
    content = json.dumps({"pages": [{"page": 7, "rows": rows}]})
    return {"choices": [{"finish_reason": finish, "message": {"content": content}}]}


@pytest.fixture
def groq(monkeypatch):
    sent = []
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    def answer(result):
        monkeypatch.setattr(groq_client, "_post", lambda body, key: sent.append(body) or result)
        return sent

    return answer


def test_public_upload_is_off_without_a_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert site.get("/api/mode").json() == {"upload": ""}
    assert site.post("/api/read", content=JPEG).status_code == 404
    assert client.get("/api/mode").json() == {"upload": "full"}


def test_public_upload_reads_and_checks_one_page(groq):
    blank = {"n": "", "q": None, "u": "", "x": None}
    sent = groq(reply([ROWS[0] | {"n": "", "x": None}, ROWS[1] | blank]))
    r = site.post("/api/read", content=JPEG).json()
    assert r["verdict"]["outcome"] == "accept" and r["page"]["page"] == 1
    assert sent[0]["temperature"] == 0
    site.post("/api/read?again=true", content=JPEG)
    assert sent[1]["temperature"] > 0
    change = {"page": 1, "row": 0, "action": "amount", "value": "21.00"}
    assert site.post("/api/check", json={"page": r["page"], "edits": []}).json()["outcome"] == "accept"
    assert site.post("/api/check", json={"page": r["page"], "edits": [change]}).json()["outcome"] == "review"


def test_every_field_is_required_in_the_strict_schema():
    row = groq_client.strict(ReadPages.model_json_schema())["$defs"]["ReadRow"]
    assert set(row["required"]) == set("tdnquax") and row["additionalProperties"] is False


@pytest.mark.parametrize("result", [reply([]), reply(ROWS, "length"), {}, {"choices": [{"message": {"content": "hi"}}]}])
def test_a_useless_reply_is_an_error_not_a_result(groq, result):
    groq(result)
    assert site.post("/api/read", content=JPEG).status_code == 502


def test_public_upload_refusals(groq, monkeypatch):
    groq(reply(ROWS))
    assert site.post("/api/read", content=png()).status_code == 422
    assert site.post("/api/read", content=JPEG, headers={"Origin": "https://evil.example"}).status_code == 403
    assert site.post("/api/read", content=JPEG + b"x" * 3_500_000).status_code == 413

    def busy(body, key):
        raise groq_client.Busy

    monkeypatch.setattr(groq_client, "_post", busy)
    assert site.post("/api/read", content=JPEG).status_code == 429
