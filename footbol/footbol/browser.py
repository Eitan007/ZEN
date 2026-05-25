"""Headless Chromium fetch (same role as the old C++ browser.cpp)."""

from __future__ import annotations

import shutil
import subprocess

from footbol.constants import CHROMIUM_CANDIDATES


def _find_chromium() -> str:
    for name in CHROMIUM_CANDIDATES:
        path = shutil.which(name)
        if path:
            return path
    raise RuntimeError(
        "No headless browser found. Install chromium or google-chrome."
    )


def fetch_html_headless(url: str, virtual_time_ms: int = 8000) -> str:
    browser = _find_chromium()
    cmd = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        f"--virtual-time-budget={virtual_time_ms}",
        "--dump-dom",
        url,
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 and not result.stdout:
        raise RuntimeError(f"Headless browser failed for {url}")
    return result.stdout
