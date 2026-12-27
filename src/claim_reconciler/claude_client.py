"""The only file that talks to a model. Uses Claude Code (`claude -p`) with the signed-in plan.

To use another provider, replace `ask` with a function that has the same arguments and result.
"""

import base64
import hashlib
import json
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

MODEL = "claude-haiku-5-5"
EFFORT = "low"


class FailedRead(Exception):
    """The reply was cut off, refused, or did not match the format."""


class AllowanceUsedUp(Exception):
    """The plan's allowance is used up. Run the same command again after it resets."""


def _key(system: str, prompt: str, images: list[bytes], schema: str, model: str, effort: str, attempt: int) -> str:
    h = hashlib.sha256()
    for part in (system, prompt, schema, model, effort, str(attempt)):
        h.update(part.encode() + b"\0")
    for image in images:
        h.update(hashlib.sha256(image).digest())
    return h.hexdigest()[:24]


def _call(system: str, content: list[dict], schema: str, model: str, effort: str, timeout: int) -> dict:
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("Claude Code is not installed or not on PATH")
    args = [
        exe, "-p", "--model", model, "--effort", effort, "--safe-mode", "--strict-mcp-config", "--tools", "",
        "--no-session-persistence", "--system-prompt", system, "--input-format", "stream-json",
        "--output-format", "stream-json", "--verbose", "--json-schema", schema,
    ]  # fmt: skip
    message = json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"
    # An empty working folder and no tools: a reader cannot see answer files or earlier runs.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as empty:
        try:
            p = subprocess.run(args, input=message, capture_output=True, text=True, encoding="utf-8",
                               timeout=timeout, cwd=empty)  # fmt: skip
        except subprocess.TimeoutExpired as e:
            raise FailedRead(f"no reply within {timeout} seconds") from e
    result, limits = None, {}
    for text in p.stdout.splitlines():
        try:
            event = json.loads(text)
        except ValueError:
            continue
        if event.get("type") == "rate_limit_event":
            limits = event.get("rate_limit_info") or {}
        elif event.get("type") == "result":
            result = event
    failed = result is None or result.get("is_error")
    if failed and limits.get("status") == "rejected":
        when = datetime.fromtimestamp(limits["resetsAt"]).strftime("%d %b %H:%M") if limits.get("resetsAt") else "later"
        raise AllowanceUsedUp(f"Claude allowance used up; resets {when}")
    if failed:
        detail = (result or {}).get("result") or p.stderr or f"exit code {p.returncode}"
        raise FailedRead(str(detail)[-400:])
    result["limits"] = limits
    return result


def ask[T: BaseModel](
    shape: type[T], system: str, prompt: str, images: list[bytes], steps: Path, name: str,
    attempt: int = 1, model: str = MODEL, effort: str = EFFORT, timeout: int = 900,
) -> T:  # fmt: skip
    """Send page images, get back a validated object. Finished calls are read from `steps` instead of repeated."""
    schema = json.dumps(shape.model_json_schema(), separators=(",", ":"))
    saved = steps / f"{name}-{_key(system, prompt, images, schema, model, effort, attempt)}.json"
    if saved.exists():
        return shape.model_validate(json.loads(saved.read_text(encoding="utf-8"))["output"])
    content: list[dict] = []
    for image in images:
        data = base64.standard_b64encode(image).decode()
        kind = "image/png" if image.startswith(b"\x89PNG") else "image/jpeg"
        content.append({"type": "image", "source": {"type": "base64", "media_type": kind, "data": data}})
    content.append({"type": "text", "text": prompt})

    started = time.time()
    result = _call(system, content, schema, model, effort, timeout)
    try:
        output = shape.model_validate(result.get("structured_output"))
    except ValidationError as e:
        raise FailedRead(f"reply did not match the format: {e.errors()[0]['msg']}") from e
    u = result.get("usage", {})
    record = {
        "name": name, "model": model, "effort": effort, "attempt": attempt, "images": len(images),
        "seconds": round(time.time() - started, 1),
        "input_tokens": sum(u.get(k) or 0 for k in
                            ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
        "output_tokens": u.get("output_tokens", 0),
        "thinking_tokens": (u.get("output_tokens_details") or {}).get("thinking_tokens", 0),
        "list_price_usd": result.get("total_cost_usd", 0), "limits": result["limits"].get("unifiedWindows", {}),
        "output": output.model_dump(exclude_defaults=True),
    }  # fmt: skip
    steps.mkdir(parents=True, exist_ok=True)
    part = saved.with_suffix(".part")
    part.write_text(json.dumps(record), encoding="utf-8")
    part.replace(saved)
    return output
