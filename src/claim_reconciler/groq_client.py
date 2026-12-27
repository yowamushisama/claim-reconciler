"""Reads one page with a free model on Groq. Only the public site's upload uses this.

The measured results in the README come from Claude (claude_client.py), not from this model.
"""

import base64
import json
import time
import urllib.error
import urllib.request

from .models import ReadPage, ReadRow
from .reader import SYSTEM

URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "qwen/qwen3.8-27b"
# The free plan allows only 1,000 reply tokens a minute, so rows come back as short text lines instead of JSON.
MAX_REPLY = 950
MAX_WAIT = 65


class Busy(Exception):
    """The free allowance is used up for now."""


class Unreadable(Exception):
    """No usable reading came back."""


PROMPT = """This image is one page of a bill. Copy every printed table row, top to bottom, one output line per row.
Identical rows are separate charges: copy each of them. Skip the letterhead, page number and column headings.

Each output line has exactly five fields separated by |
kind|description|quantity|unit price|amount

kind is one of:
section = heading that starts a group of items
charge = a billed item; refund = an item given back; discount; tax
subtotal = printed total of one section
carried = "carried forward" or "brought forward" running total
summary_heading = heading of the account summary; summary = a section total repeated in that summary
grand_total = the final amount due

description is the item or heading text only. Leave out dates, codes and line numbers, even if they have a column.
Leave a field empty if it is not printed. Copy amounts exactly as printed, keeping any minus sign, brackets or CR.
Copy digits exactly, even if a sum looks wrong. Output only these lines. If the image is not a bill, output NONE."""


def parse(text: str) -> list[ReadRow]:
    """Every line must fit the format. A reply that is only partly usable is refused, not patched up."""
    rows = []
    for line in text.strip().splitlines():
        if not line.strip() or line.startswith("```"):
            continue
        fields = [f.strip() for f in line.split("|")]
        if len(fields) != 5:
            raise ValueError("wrong number of fields")
        t, d, q, u, a = fields
        rows.append(ReadRow(t=t, d=d, q=int(q) if q else None, u=u or None, a=a or None))
    return rows


def _post(body: dict, key: str) -> dict:
    data = json.dumps(body).encode()
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "python-client/1.0"}
    waited = False
    while True:
        try:
            with urllib.request.urlopen(urllib.request.Request(URL, data, headers), timeout=90) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                try:
                    wait = float(e.headers.get("retry-after", ""))
                except ValueError:
                    wait = MAX_WAIT + 1
                if waited or wait > MAX_WAIT:
                    raise Busy from e
                waited = True
                time.sleep(wait + 1)
                continue
            raise Unreadable(f"the AI service answered with error {e.code}") from e
        except (OSError, ValueError) as e:
            raise Unreadable("the AI service could not be reached") from e


def read_page(jpeg: bytes, key: str, again: bool = False) -> ReadPage:
    image = "data:image/jpeg;base64," + base64.standard_b64encode(jpeg).decode()
    reply = _post(
        {
            "model": MODEL,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": [
                    {"type": "text", "text": PROMPT},
                    {"type": "image_url", "image_url": {"url": image}},
                ]},
            ],
            "reasoning_effort": "none",
            "temperature": 0.6 if again else 0,  # a second reading at 0 would only repeat the first
            "max_completion_tokens": MAX_REPLY,
        },
        key,
    )  # fmt: skip
    try:
        choice = reply["choices"][0]
        text = choice["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise Unreadable("the reply did not have the right format") from e
    if choice.get("finish_reason") == "length":
        raise Unreadable("this page has more lines than the free AI plan can return, so try a shorter page")
    if not text or text.strip() == "NONE":
        raise Unreadable("no bill lines were found in this image")
    try:
        return ReadPage(page=1, rows=parse(text))
    except ValueError as e:  # includes pydantic's ValidationError
        raise Unreadable("the reply did not have the right format") from e
