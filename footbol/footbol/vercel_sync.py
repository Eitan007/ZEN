"""Publish the local public JSON files to the Vercel data endpoint."""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from footbol.config import string as config_string

PUBLIC_FILES = ("dashboard.json", "site.json", "backtest.json")


def sync_public_data(data_dir: str | None = None) -> dict[str, object]:
    """Upload public JSON after a successful local daily job.

    The token is sent only in the request header. It is never included in the
    published JSON document or printed in an error message.
    """

    endpoint = os.getenv("FOOTBOL_VERCEL_SYNC_URL", "").strip()
    if not endpoint:
        return {"enabled": False, "files": []}
    token = os.getenv("FOOTBOL_SYNC_TOKEN", "").strip()
    if not token:
        raise ValueError("FOOTBOL_SYNC_TOKEN is required when Vercel sync is enabled.")

    root = Path(data_dir or config_string("FOOTBOL_STATIC_DATA_DIR", "publish.static_data_dir", "web/public/data"))
    files: dict[str, object] = {}
    for name in PUBLIC_FILES:
        source = root / name
        if source.is_file():
            files[name] = json.loads(source.read_text(encoding="utf-8"))
    if not files:
        raise ValueError(f"No public JSON files were found in {root}.")

    payload = json.dumps({"files": files}, separators=(",", ":")).encode("utf-8")
    request = Request(
        endpoint,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "ZEN-local-publisher/1.0",
        },
    )
    try:
        with urlopen(request, timeout=45) as response:
            raw_response = response.read().decode("utf-8", errors="replace")
            try:
                body = json.loads(raw_response)
            except json.JSONDecodeError:
                body = {"message": raw_response[:500]}
            if response.status < 200 or response.status >= 300:
                detail = body.get("error") or body.get("message") if isinstance(body, dict) else ""
                suffix = f": {detail}" if detail else "."
                raise RuntimeError(f"Vercel sync failed with HTTP {response.status}{suffix}")
    except HTTPError as error:
        raw_response = error.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw_response)
        except json.JSONDecodeError:
            body = {"message": raw_response[:500]}
        detail = body.get("error") or body.get("message") if isinstance(body, dict) else ""
        suffix = f": {detail}" if detail else "."
        raise RuntimeError(f"Vercel sync failed with HTTP {error.code}{suffix}") from error
    except URLError as error:
        raise RuntimeError("Vercel sync could not reach the website.") from error
    return {"enabled": True, "files": list(files), "response": body}
