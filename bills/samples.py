"""Makes the two sample bills for trying the upload. A clinic layout that the bill generator does not use.

python -m bills.samples
"""

from pathlib import Path

import pymupdf

OUT = Path(__file__).parent.parent / "web" / "static" / "samples"
LABS = [("Comprehensive metabolic panel", 1, 4825), ("Lipid panel", 1, 3650), ("Venipuncture", 2, 1800)]
VISIT = [("Office visit, established patient", 1, 18500), ("Electrocardiogram, 12 lead", 1, 9240),
         ("Influenza vaccine", 1, 4175), ("Vaccine administration", 1, 2600), ("Sterile dressing", 3, 1215)]  # fmt: skip


def cash(cents: int) -> str:
    return f"{cents / 100:,.2f}"


def section(name: str, items: list) -> tuple[str, int]:
    total = sum(q * u for _, q, u in items)
    rows = "".join(
        f"<tr><td>{d}</td><td class=r>{q}</td><td class=r>{cash(u)}</td><td class=r>{cash(q * u)}</td></tr>"
        for d, q, u in items
    )
    head = f"<tr><td colspan=4><b>{name}</b></td></tr>"
    foot = f"<tr><td colspan=3 class=r><i>{name} total</i></td><td class=r><i>{cash(total)}</i></td></tr>"
    return head + rows + foot, total


def make(name: str, error: int) -> None:
    (a, ta), (b, tb) = section("Clinic visit", VISIT), section("Laboratory", LABS)
    credit = 2500
    html = f"""<h2>Riverbend Family Clinic</h2><p>Statement of charges. Synthetic sample, not a real bill.</p>
    <table><tr><th>Service</th><th class=r>Units</th><th class=r>Rate</th><th class=r>Charge</th></tr>{a}{b}
    <tr><td colspan=3>Prompt payment discount</td><td class=r>({cash(credit)})</td></tr>
    <tr><td colspan=3 class=r><b>TOTAL DUE</b></td><td class=r><b>${cash(ta + tb - credit + error)}</b></td></tr></table>"""
    css = """* {font-family: serif; font-size: 12px} h2 {font-size: 22px} table {width: 100%; border-collapse: collapse}
    td, th {padding: 6px 4px; border-bottom: 1px solid #999; text-align: left} .r {text-align: right}"""
    with pymupdf.open() as doc:
        page = doc.new_page(width=612, height=612)
        page.insert_htmlbox(pymupdf.Rect(50, 40, 562, 590), html, css=css)
        page.get_pixmap(dpi=150).save(OUT / name)


if __name__ == "__main__":
    make("clinic-bill.png", 0)
    make("clinic-bill-wrong-total.png", 1800)
