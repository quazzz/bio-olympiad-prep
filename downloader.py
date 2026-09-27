"""
downloader.py
=============
Small helper for fetching a PDF from a URL so it can be parsed.

Used by the "import a new year" and "import an answer key" features in the
app, and can also be used from the command line via parser.py --url ...
"""

import re
from pathlib import Path

import requests

DEFAULT_HEADERS = {
    # A normal browser-like User-Agent avoids some servers rejecting bare
    # "python-requests" clients.
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/pdf,*/*",
}


class DownloadError(Exception):
    """Raised when a URL can't be fetched or doesn't look like a PDF."""


def _safe_filename(url: str, fallback: str = "download.pdf") -> str:
    name = url.rsplit("/", 1)[-1].split("?", 1)[0]
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", name) or fallback
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name


def download_pdf(url: str, dest_dir: Path, timeout: int = 30) -> Path:
    """
    Download the PDF at `url` into `dest_dir` and return the local file path.
    Raises DownloadError on any network problem or if the response doesn't
    look like a PDF.
    """
    if not re.match(r"^https?://", url.strip(), re.IGNORECASE):
        raise DownloadError("Please provide a full http(s):// URL to a PDF file.")

    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    try:
        resp = requests.get(url.strip(), headers=DEFAULT_HEADERS, timeout=timeout)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise DownloadError(f"Could not download the file: {exc}") from exc

    content_type = resp.headers.get("Content-Type", "").lower()
    looks_like_pdf = resp.content[:4] == b"%PDF"
    if "pdf" not in content_type and not looks_like_pdf:
        raise DownloadError(
            "That URL didn't return a PDF file "
            f"(Content-Type was '{content_type or 'unknown'}'). "
            "Double-check the link."
        )

    dest_path = dest_dir / _safe_filename(url)
    dest_path.write_bytes(resp.content)
    return dest_path
