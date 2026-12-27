"""Turns page images into rows. The same instructions serve the readers and the single-prompt baseline."""

from pathlib import Path

from .claude_client import FailedRead, ask
from .models import LeadReport, ReadPage, ReadPages

SYSTEM = "You transcribe itemized hospital bills exactly as printed. You never correct, compute or guess a value."

READ = """The images are pages {pages} of one hospital bill, in that order.
Return every printed table row of every page, top to bottom, one entry per printed row. Identical rows are
separate charges: return each of them. Skip the page letterhead, page number and column headings.

Fields of a row (leave out what is not printed):
t = kind of row:
  section = heading that starts or continues a department section
  charge = a billed item; refund = an item given back; discount; tax
  subtotal = printed total of one section
  carried = "carried forward" or "brought forward" running total
  summary_heading = heading of the account summary; summary = a section total repeated in that summary
  grand_total = the final amount due
d = the description or heading text only, exactly as printed, without date, code or line number
n = printed line number
q = quantity
u = unit price, exactly as printed
a = amount, exactly as printed, keeping any minus sign, brackets or CR
x = only when one item is split over a page break: "bottom" on the first half (description at the foot of the
  page with no amount), "top" on the second half (rest of the description and the amounts at the top of the
  next page). Report each half on its own page and do not merge them.

Copy digits exactly, even if a sum looks wrong."""

LEAD = """The images are all {count} pages of one hospital bill, in order. Do not list the items.
Return each department section once, in order, with its name, first page, last page and its printed section total,
then the final amount due and the page it is printed on. Copy amounts exactly as printed, even if they look wrong."""


def page_images(pdf: Path, dpi: int = 130) -> list[bytes]:
    import pymupdf  # not installed on the public site, which never opens a PDF

    images = []
    with pymupdf.open(pdf) as doc:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
            png = pix.tobytes("png")
            # Scans compress badly as PNG.
            images.append(png if len(png) < 400_000 else pix.tobytes("jpeg", jpg_quality=88))
    return images


def read_pages(
    images: list[bytes], numbers: list[int], steps: Path, name: str, attempt: int = 1, instructions: str = READ
) -> list[ReadPage]:
    prompt = instructions.format(pages=", ".join(map(str, numbers)))
    chosen = [images[n - 1] for n in numbers]
    reply = ask(ReadPages, SYSTEM, prompt, chosen, steps, name, attempt)
    if [p.page for p in reply.pages] != numbers:
        raise FailedRead(f"asked for pages {numbers}, got {[p.page for p in reply.pages]}")
    return reply.pages


def read_lead(images: list[bytes], steps: Path, attempt: int = 1) -> LeadReport:
    return ask(LeadReport, SYSTEM, LEAD.format(count=len(images)), images, steps, "lead", attempt)
