"""Makes synthetic hospital bills as PDFs, each with a JSON answer file.

    python -m bills.generate dev
Everything is invented. No real patient, hospital or price list is used.
"""

import argparse
import hashlib
import io
import json
import random
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageFilter

HERE = Path(__file__).parent
CATALOGUE = {
    "Room and Board": [("Semi-private room, daily rate", 148500), ("Telemetry monitoring, per day", 42000)],
    "Pharmacy": [("Acetaminophen 500 mg tablet", 385), ("Cefazolin 1 g injection", 4275),
                 ("Heparin 5,000 units injection", 2860), ("Ondansetron 4 mg injection", 3140),
                 ("Sodium chloride 0.9% 1 L", 6425), ("Pantoprazole 40 mg tablet", 1215)],
    "Laboratory": [("Complete blood count", 9850), ("Comprehensive metabolic panel", 18725),
                   ("Prothrombin time", 6240), ("Blood culture, aerobic", 21480), ("Urinalysis", 5595)],
    "Radiology": [("Chest X-ray, 2 views", 38900), ("CT abdomen with contrast", 284650),
                  ("Ultrasound, limited", 71225), ("Portable X-ray fee", 14500)],
    "Operating Room": [("Operating room time, 15 min", 98750), ("Surgical pack, general", 42380),
                       ("Suture, absorbable", 3815), ("Sterile drape set", 7690)],
    "Anesthesia": [("Anesthesia time, 15 min", 31200), ("Propofol 200 mg vial", 8840),
                   ("Airway supplies", 12475)],
    "Medical Supplies": [("IV start kit", 2955), ("Wound dressing, large", 4820), ("Foley catheter tray", 9135),
                         ("Compression sleeves, pair", 11860), ("Exam gloves, box", 1745)],
    "Physical Therapy": [("Therapeutic exercise, 15 min", 14325), ("Gait training, 15 min", 13890),
                         ("Evaluation, moderate complexity", 32650)],
    "Respiratory Care": [("Nebulizer treatment", 11975), ("Oxygen, per hour", 1865), ("Incentive spirometer", 3420)],
    "Emergency Services": [("Emergency visit, level 4", 217500), ("IV push, initial", 28640), ("Triage fee", 19500)],
}  # fmt: skip
# Column x positions on a 612 pt wide page. Numbers are right-aligned to their x.
LAYOUTS = {
    "A": dict(cols=dict(n=40, date=70, code=125, d=180, q=400, u=480, a=570), row=22, neg="-", font="helv",
              hospital="Northfield General Hospital", rows=27),
    "B": dict(cols=dict(date=40, d=100, q=370, u=465, a=570), row=20, neg="CR", font="tiro",
              hospital="St. Brennan Medical Center", rows=30),
    "C": dict(cols=dict(d=40, code=290, date=350, u=465, q=495, a=575), row=21, neg="()", font="cour",
              hospital="Lakeview Regional Health", rows=28),
}  # fmt: skip


def show(cents: int, neg: str) -> str:
    s = f"{abs(cents) // 100:,}.{abs(cents) % 100:02d}"
    return s if cents >= 0 else {"-": f"-{s}", "CR": f"{s} CR", "()": f"({s})"}[neg]


class Builder:
    """Lays rows onto pages and records the answer at the same moment."""

    def __init__(self, rng: random.Random, layout: str, pages: int):
        self.rng, self.layout, self.n_pages = rng, LAYOUTS[layout], pages
        self.pages: list[list[dict]] = [[]]
        self.answer: list[dict] = []
        self.section, self.running, self.line_no = None, 0, 0
        self.totals: list[tuple[str, int]] = []

    @property
    def room(self) -> int:
        return self.layout["rows"] - len(self.pages[-1])

    def put(self, kind: str, d: str, **k) -> None:
        self.pages[-1].append(dict(kind=kind, d=d, **k))

    def new_page(self) -> None:
        self.pages.append([])
        if self.section:
            self.put("section", f"{self.section} (continued)")

    def item(self, kind: str, d: str, amount: int, q: int | None = None, u: int | None = None) -> None:
        self.line_no += 1
        first = len(self.pages)
        splits = self.room == 1 and kind == "charge" and " " in d and first < self.n_pages - 1
        extra = dict(date=f"{self.rng.randint(1, 12):02d}/{self.rng.randint(1, 28):02d}",
                     code=str(self.rng.randint(10000, 99999)), n=self.line_no)  # fmt: skip
        if splits:
            head, tail = d.rsplit(" ", 1)
            self.put(kind, head, **extra)
            pos = len(self.pages[-1])
            self.new_page()
            self.put(kind, tail, q=q, u=u, a=amount)
            on = [first, first + 1]
        else:
            self.put(kind, d, q=q, u=u, a=amount, **extra)
            on, pos = [first], len(self.pages[-1])
        self.running += amount
        self.answer.append(dict(type=kind, pages=on, pos=pos, section=self.section, description=d, qty=q,
                                unit_cents=u, amount_cents=amount))  # fmt: skip

    def open(self, name: str) -> None:
        self.section, self.running = name, 0
        self.put("section", name)

    def close(self) -> None:
        self.put("subtotal", f"Total {self.section}", a=self.running)
        self.totals.append((self.section, self.running))
        self.section = None


def compose(rng: random.Random, layout: str, pages: int) -> tuple[Builder, int]:
    b = Builder(rng, layout, pages)
    body = pages - 1  # the last page is the account summary
    names = rng.sample(list(CATALOGUE), min(len(CATALOGUE), max(2, 2 + pages // 6)))
    per_section = b.layout["rows"] * body // len(names)
    for i, name in enumerate(names):
        last = i == len(names) - 1
        if b.room < 5:
            b.new_page()
        b.open(name)
        count = 0
        while True:
            at_end = len(b.pages) == body
            if at_end and b.room <= 2:
                break
            if not last and count >= per_section - 3 and b.room >= 2:
                break
            if b.room <= 2 and not at_end and rng.random() < 0.5 and b.room >= 1:
                b.put("carried", "Carried forward", a=b.running)
                b.new_page()
                b.put("carried", "Brought forward", a=b.running)
            elif b.room == 0:
                b.new_page()
            d, u = rng.choice(CATALOGUE[name])
            u += rng.choice([0, 0, 0, 5, 130, 1275])
            q = 1 if name == "Room and Board" else rng.choice([1, 1, 1, 2, 3, 4, 12])
            roll = rng.random()
            repeats = 2 if roll < 0.12 and b.room >= 4 else 1  # genuine identical neighbours
            if roll > 0.96 and count > 2 and b.room >= 2:
                b.item("refund", f"Refund: {d}", -q * u, q, u)
            else:
                for _ in range(repeats):
                    b.item("charge", d, q * u, q, u)
            count += repeats
        if count > 8 and rng.random() < 0.3 and b.room >= 2:
            b.item("discount", "Contract discount", -(b.running // 20))
        b.close()
        if len(b.pages) == body and b.room < 5:
            break
    while len(b.pages) < pages:
        b.new_page()
    b.put("summary_heading", "ACCOUNT SUMMARY")
    for name, total in b.totals:
        b.put("summary", name, a=total)
    subtotal = sum(t for _, t in b.totals)
    total = subtotal
    for kind, d, amount in (
        ("discount", "Prompt payment discount", -(subtotal * rng.choice([2, 3, 5]) // 100)),
        ("tax", "State health care tax", subtotal * rng.choice([1, 2]) // 100),
    ):
        if rng.random() < 0.7:
            b.item(kind, d, amount)
            total += amount
    b.put("grand_total", "TOTAL AMOUNT DUE", a=total)
    return b, total


def spoil(b: Builder, rng: random.Random) -> str:
    """Misprint one total. The right outcome for this bill is review."""
    kind = rng.choice(["grand_total", "subtotal"])
    rows = [r for page in b.pages for r in page if r["kind"] == kind]
    rng.choice(rows)["a"] += rng.choice([-1, 1]) * rng.choice([1, 900, 1000, 20000])
    return kind


def draw(b: Builder, bill_id: str) -> pymupdf.Document:
    L, doc = b.layout, pymupdf.open()
    bold = {"helv": "hebo", "tiro": "tibo", "cour": "cobo"}[L["font"]]
    size = 8.5 if L["font"] == "cour" else 9.5

    def right(page, x, y, text, font):
        page.insert_text((x - pymupdf.get_text_length(text, font, size), y), text, fontname=font, fontsize=size)

    labels = dict(n="Line", date="Date", code="Code", d="Description", q="Qty", u="Unit price", a="Amount")
    for number, rows in enumerate(b.pages, 1):
        page = doc.new_page(width=612, height=792)
        page.insert_text((40, 40), L["hospital"], fontname=bold, fontsize=14)
        page.insert_text((40, 56), f"Itemized statement {bill_id}   SYNTHETIC - NOT A REAL BILL",
                         fontname=L["font"], fontsize=8)  # fmt: skip
        page.insert_text((500, 40), f"Page {number} of {len(b.pages)}", fontname=L["font"], fontsize=9)
        for key, x in L["cols"].items():
            if key in "qua":
                right(page, x, 82, labels[key], bold)
            else:
                page.insert_text((x, 82), labels[key], fontname=bold, fontsize=size)
        page.draw_line((40, 87), (575, 87))
        y = 104
        for r in rows:
            counted = r["kind"] in ("charge", "refund", "discount", "tax")
            font = L["font"] if counted else bold
            page.insert_text((L["cols"]["d"] if counted else 40, y), r["d"], fontname=font, fontsize=size)
            for key in ("n", "date", "code"):
                if key in L["cols"] and r.get(key):
                    page.insert_text((L["cols"][key], y), str(r[key]), fontname=font, fontsize=size)
            if r.get("q") is not None:
                right(page, L["cols"]["q"], y, str(r["q"]), font)
            if r.get("u") is not None:
                right(page, L["cols"]["u"], y, show(r["u"], L["neg"]), font)
            if r.get("a") is not None:
                right(page, L["cols"]["a"], y, show(r["a"], L["neg"]), font)
            y += L["row"]
    return doc


def scan(doc: pymupdf.Document, rng: random.Random) -> pymupdf.Document:
    """Turn a clean PDF into something like a skewed, noisy office scan."""
    out, noise = pymupdf.open(), np.random.default_rng(rng.randint(0, 2**31))
    for page in doc:
        pix = page.get_pixmap(dpi=130, colorspace=pymupdf.csGRAY)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        img = img.rotate(rng.uniform(-1.2, 1.2), fillcolor=255, resample=Image.Resampling.BICUBIC)
        img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 0.7)))
        a = np.asarray(img, dtype=np.float32) * 0.88 + 18 + noise.normal(0, 11, (img.height, img.width))
        a[noise.random(a.shape) < 0.0008] = 40
        buf = io.BytesIO()
        Image.fromarray(a.clip(0, 255).astype(np.uint8)).save(buf, "JPEG", quality=60)
        out.new_page(width=612, height=792).insert_image(pymupdf.Rect(0, 0, 612, 792), stream=buf.getvalue())
    return out


def make(out: Path, bill_id: str, pages: int, layout: str, seed: int, wrong: bool, noisy: bool) -> dict:
    rng = random.Random(seed)
    b, total = compose(rng, layout, pages)
    assert len(b.pages) == pages, (bill_id, len(b.pages), pages)
    assert all(len(p) <= b.layout["rows"] for p in b.pages), bill_id
    spoiled = spoil(b, rng) if wrong else None
    doc = draw(b, bill_id)
    if noisy:
        doc = scan(doc, rng)
    out.mkdir(parents=True, exist_ok=True)
    doc.set_metadata({})
    (out / f"{bill_id}.pdf").write_bytes(doc.tobytes(garbage=3, deflate=True, no_new_id=True))
    answer = dict(bill=bill_id, pages=pages, layout=layout, noisy=noisy, misprinted=spoiled,
                  expected="review" if wrong else "accept", true_total_cents=total, rows=b.answer,
                  printed=[[{k: r.get(k) for k in ("kind", "d", "q", "u", "a")} for r in p] for p in b.pages])  # fmt: skip
    (out / f"{bill_id}.json").write_text(json.dumps(answer, indent=1), encoding="utf-8")
    return answer


# pages, layout, wrong total, noisy
DEV = [
    (5, "A", 0, 0), (5, "B", 0, 0), (5, "A", 1, 0), (5, "B", 0, 1), (5, "A", 0, 1),
    (20, "A", 0, 0), (20, "B", 0, 0), (20, "B", 1, 0), (20, "A", 0, 1),
    (50, "A", 0, 0), (50, "B", 0, 0), (50, "A", 0, 1),
]  # fmt: skip


# Run once, after the code is frozen. Layout C never appears in the development set.
LOCKED = [
    (5, "A", 0, 0), (5, "B", 0, 1), (5, "C", 0, 0), (5, "C", 1, 0), (5, "A", 0, 0), (5, "B", 1, 0), (5, "C", 0, 1),
    (5, "B", 0, 0),
    (20, "A", 0, 0), (20, "B", 0, 0), (20, "C", 0, 0), (20, "C", 1, 0), (20, "A", 0, 1), (20, "B", 0, 1),
    (20, "C", 0, 0),
    (50, "A", 0, 0), (50, "B", 0, 1), (50, "C", 0, 0), (50, "C", 0, 1), (50, "A", 1, 0),
]  # fmt: skip


# A stream of incoming bills for the watcher demonstration.
LIVE = [(5, "AB"[i % 2], i in (3, 12), i in (5, 14)) for i in range(18)]
LIVE2 = [(5, "AB"[i % 2], False, False) for i in range(6)]  # arrives after LIVE, for the release of v3


def make_set(name: str, spec: list, seed: int) -> None:
    out, hashes = HERE / name, {}
    ids = [f"{name}-{i:02d}-{s[0]}p" for i, s in enumerate(spec, 1)]
    with ProcessPoolExecutor(4) as pool:
        jobs = [
            pool.submit(make, out, bill_id, pages, layout, seed + i, bool(wrong), bool(noisy))
            for i, (bill_id, (pages, layout, wrong, noisy)) in enumerate(zip(ids, spec, strict=True), 1)
        ]
        for job in jobs:
            job.result()
    for bill_id in ids:
        for ext in ("pdf", "json"):
            hashes[f"{bill_id}.{ext}"] = hashlib.sha256((out / f"{bill_id}.{ext}").read_bytes()).hexdigest()
    (out / "HASHES.json").write_text(json.dumps(hashes, indent=1), encoding="utf-8")
    print(f"{name}: {len(spec)} bills, {sum(s[0] for s in spec)} pages")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("set", choices=["dev", "locked", "live", "live2"])
    chosen = ap.parse_args().set
    if chosen == "dev":
        make_set("dev", DEV, 1000)
    elif chosen == "live":
        make_set("live", LIVE, 50000)
    elif chosen == "live2":
        make_set("live2", LIVE2, 60000)
    elif (HERE / "locked").exists():
        raise SystemExit("The locked set already exists and must not change.")
    else:
        make_set("locked", LOCKED, 90000)
