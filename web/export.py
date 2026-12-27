"""Copies chosen finished runs into web/examples so the site can show them without a model.

python -m web.export dev-10-50p dev-03-5p dev-04-5p
"""

import json
import sys
from pathlib import Path

import pymupdf

from bills.generate import LAYOUTS

ROOT = Path(__file__).parent.parent


def export(bill: str) -> None:
    run = ROOT / "runs" / "pipeline" / bill
    source = ROOT / "bills" / bill.split("-")[0]
    answer = json.loads((source / f"{bill}.json").read_text(encoding="utf-8"))
    calls = [json.loads(p.read_text(encoding="utf-8")) for p in (run / "steps").glob("*.json")]
    out = ROOT / "web" / "examples" / bill
    out.mkdir(parents=True, exist_ok=True)
    data = json.loads((run / "reading.json").read_text(encoding="utf-8")) | {
        "bill": bill,
        "page_count": answer["pages"],
        "noisy": answer["noisy"],
        # Where rows sit on the page, taken from the bill generator (not from the model), as parts of page height.
        "first_row": 104 / 792,
        "row_step": LAYOUTS[answer["layout"]]["row"] / 792,
        "outcome": json.loads((run / "verdict.json").read_text(encoding="utf-8"))["outcome"],
        "calls": len(calls),
        "tokens": sum(c["input_tokens"] + c["output_tokens"] for c in calls),
        "reread": sorted({p["page"] for c in calls if c["name"].startswith("reread") for p in c["output"]["pages"]}),
    }
    (out / "example.json").write_text(json.dumps(data), encoding="utf-8", newline="\n")
    with pymupdf.open(source / f"{bill}.pdf") as doc:
        for n, page in enumerate(doc, 1):
            pix = page.get_pixmap(dpi=110, colorspace=pymupdf.csGRAY)
            (out / f"{n}.jpg").write_bytes(pix.tobytes("jpeg", jpg_quality=60))


if __name__ == "__main__":
    for name in sys.argv[1:]:
        export(name)
