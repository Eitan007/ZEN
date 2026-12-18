"""Headless Chromium fetch (same role as the old C++ browser.cpp)."""

from __future__ import annotations

import shutil
import subprocess
import os
import signal
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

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
    """Read a rendered source page without leaving a browser worker behind."""

    browser = _find_chromium()
    # A new temporary profile prevents Chromium from reusing a locked profile
    # or keeping data from a previous source read.  Chromium starts child
    # workers, so this function also creates a process group and removes the
    # complete group when a page gets stuck.
    with TemporaryDirectory(prefix="footbol-chromium-") as profile_dir:
        cmd = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-background-networking",
            "--disable-extensions",
            "--no-first-run",
            "--no-default-browser-check",
            f"--user-data-dir={profile_dir}",
            f"--virtual-time-budget={virtual_time_ms}",
            "--dump-dom",
            url,
        ]
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            stdout, _stderr = process.communicate(
                timeout=max(30, (virtual_time_ms // 1000) + 25)
            )
        except subprocess.TimeoutExpired as exc:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
            raise RuntimeError(f"Headless browser timed out for {url}") from exc
    if process.returncode != 0 and not stdout:
        raise RuntimeError(f"Headless browser failed for {url}")
    if not stdout:
        raise RuntimeError(f"Headless browser returned no page for {url}")
    return stdout


def fetch_html_direct(url: str, timeout_seconds: int = 30) -> str:
    """Fetch a source page without starting Chromium.

    Soccerway puts its completed-results feed in the normal page response.
    This is faster and more reliable for team form refreshes than rendering a
    full browser page for every team.
    """

    request = Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "Chrome/131.0 Safari/537.36"
            )
        },
    )
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            payload = response.read()
            charset = response.headers.get_content_charset() or "utf-8"
    except Exception as exc:  # pragma: no cover - exact network errors vary
        raise RuntimeError(f"Direct source fetch failed for {url}: {exc}") from exc
    return payload.decode(charset, errors="replace")
