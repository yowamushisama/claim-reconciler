"""Reads one page with a free model on Groq. Only the public site's upload uses this.

The measured results in the README come from Claude (claude_client.py), not from this model.
"""

import base64
import json
import time
import urllib.error
import urllib.request

from pydantic import ValidationError

from .models import ReadPage, ReadPages
from .reader import READ, SYSTEM

URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "qwen/qwen3.8-27b"
# The free plan allows 8,000 tokens a minute. An image counts as 2,048 and the reply limit counts in full.
MAX_REPLY = 4500
MAX_WAIT = 65


class Busy(Exception):
    """The free allowance is used up for now."""


class Unreadable(Exception):
    """No usable reading came back."""


def strict(schema: dict) -> dict:
    """Groq's strict mode wants every field listed as required and no extra ones."""
    if isinstance(schema, list):
        return [strict(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: strict(v) for k, v in schema.items() if k not in ("default", "title")}
    if schema.get("type") == "object" and isinstance(schema.get("properties"), dict):
        out["properties"] = {k: strict(v) for k, v in schema["properties"].items()}
        out |= {"required": list(schema["properties"]), "additionalProperties": False}
    return out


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
                    {"type": "text", "text": READ.format(pages="1")},
                    {"type": "image_url", "image_url": {"url": image}},
                ]},
            ],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": "pages", "strict": True, "schema": strict(ReadPages.model_json_schema())}},
            "reasoning_effort": "none",
            "temperature": 0.6 if again else 0,  # a second reading at 0 would only repeat the first
            "max_completion_tokens": MAX_REPLY,
        },
        key,
    )  # fmt: skip
    try:
        choice = reply["choices"][0]
        if choice.get("finish_reason") == "length":
            raise Unreadable("this page has more lines than the free model can return at once")
        pages = ReadPages.model_validate_json(choice["message"]["content"]).pages
    except (KeyError, IndexError, TypeError, ValidationError) as e:
        raise Unreadable("the reply did not have the right format") from e
    if len(pages) != 1 or not pages[0].rows:
        raise Unreadable("no bill lines were found in this image")
    pages[0].page = 1
    for r in pages[0].rows:  # strict mode lists every field, so an absent value can come back as empty text
        r.n, r.u, r.a = r.n or None, r.u or None, r.a or None
    return pages[0]
