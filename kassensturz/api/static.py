"""The web app's files, served from memory with a build id, revalidation and gzip.

- Every static answer says `Cache-Control: no-cache`: the iPhone asks again with the ETag after an update instead of
  running heuristically cached old files (a 304 costs almost nothing).
- The build id is the version plus the first 10 hex digits of a SHA-256 over every file under `web/` (sorted path and
  bytes). It replaces the placeholder `__KS_BUILD__` in `index.html` (`<meta name="ks-build">`) and in `sw.js`
  (`const CACHE = "kassensturz-shell-__KS_BUILD__"`), so every new version installs a new service worker and cache.
- Text files (js, css, html, webmanifest, svg) over 1 KB are gzip-compressed once, in memory, and sent compressed when
  the client accepts gzip. API answers are never compressed (they do not pass through here).

A file that changes on disk is read again on its next request (the build id follows on the next `/` or `/sw.js`).
Only files found under `web/` are served; any other path is 404.
"""

from __future__ import annotations

import gzip
import hashlib
import mimetypes
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from starlette.responses import JSONResponse, PlainTextResponse, Response

PLACEHOLDER = b"__KS_BUILD__"
SUBSTITUTED = ("index.html", "sw.js")
COMPRESSED_SUFFIXES = (".js", ".css", ".html", ".webmanifest", ".svg")
MIN_GZIP_BYTES = 1024
MEDIA_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".webmanifest": "application/manifest+json",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".woff2": "font/woff2",
}


@dataclass(frozen=True)
class _Entry:
    stamp: tuple[int, int]  # mtime_ns, size of the file on disk
    raw: bytes  # the file as it is on disk


@dataclass(frozen=True)
class _Served:
    body: bytes
    gz: Optional[bytes]
    media_type: str
    etag: str


def _media_type(name: str) -> str:
    suffix = os.path.splitext(name)[1].lower()
    if suffix in MEDIA_TYPES:
        return MEDIA_TYPES[suffix]
    guessed = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return guessed + ("; charset=utf-8" if guessed.startswith("text/") else "")


class WebBundle:
    """The files under `root` with the build id of `version`."""

    def __init__(self, root: Path, version: str):
        self.root = Path(root)
        self.version = version
        self._lock = threading.Lock()
        self._files: dict[str, _Entry] = {}
        self._served: dict[str, _Served] = {}
        self._build_id = ""
        self._signature: tuple = ()
        with self._lock:
            self._rescan()

    # -- reading ---------------------------------------------------------------------------------------------

    def _walk(self) -> dict[str, tuple[int, int]]:
        found: dict[str, tuple[int, int]] = {}
        for folder, dirs, names in os.walk(self.root):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for name in names:
                if name.startswith("."):
                    continue
                path = Path(folder) / name
                try:
                    info = path.stat()
                except OSError:
                    continue
                found[path.relative_to(self.root).as_posix()] = (info.st_mtime_ns, info.st_size)
        return found

    def _rescan(self) -> None:
        """Read the files that are new or changed, drop the gone ones, and compute the build id again."""
        stamps = self._walk()
        signature = tuple(sorted(stamps.items()))
        if signature == self._signature:
            return
        files: dict[str, _Entry] = {}
        for name, stamp in stamps.items():
            old = self._files.get(name)
            if old is not None and old.stamp == stamp:
                files[name] = old
                continue
            try:
                files[name] = _Entry(stamp, (self.root / name).read_bytes())
            except OSError:
                continue
        digest = hashlib.sha256()
        for name in sorted(files):
            digest.update(name.encode("utf-8"))
            digest.update(files[name].raw)
        self._files = files
        self._build_id = f"{self.version}-{digest.hexdigest()[:10]}"
        self._served = {}
        self._signature = signature

    @property
    def build_id(self) -> str:
        with self._lock:
            self._rescan()
            return self._build_id

    def _changed(self, name: str) -> bool:
        entry = self._files.get(name)
        try:
            info = (self.root / name).stat()
        except OSError:
            return entry is not None
        return entry is None or entry.stamp != (info.st_mtime_ns, info.st_size)

    def get(self, name: str) -> Optional[_Served]:
        """The answer for one file (relative path, e.g. `pages/start.js`), or None."""
        if not name or any(part in ("", ".", "..") for part in name.split("/")) or "\\" in name or "\x00" in name:
            return None
        with self._lock:
            # The build id lives in index.html and sw.js: before handing them out, look at every file.
            if name in SUBSTITUTED or self._changed(name):
                self._rescan()
            entry = self._files.get(name)
            if entry is None:
                return None
            served = self._served.get(name)
            if served is None:
                body = entry.raw.replace(PLACEHOLDER, self._build_id.encode("ascii")) if name in SUBSTITUTED else entry.raw
                gz = None
                if name.endswith(COMPRESSED_SUFFIXES) and len(body) > MIN_GZIP_BYTES:
                    gz = gzip.compress(body, compresslevel=9, mtime=0)
                etag = '"' + hashlib.sha256(body).hexdigest()[:20] + '"'
                served = self._served[name] = _Served(body, gz, _media_type(name), etag)
            return served


def _accepts_gzip(header: str) -> bool:
    for part in header.split(","):
        token, _, params = part.strip().partition(";")
        if token.strip().lower() in ("gzip", "*"):
            quality = params.strip().lower()
            return not (quality.startswith("q=") and quality[2:].strip() in ("0", "0.0", "0.00", "0.000"))
    return False


def _matches(header: str, etag: str) -> bool:
    tags = {tag.strip().removeprefix("W/") for tag in header.split(",")}
    return "*" in tags or etag in tags or etag[:-1] + '-gz"' in tags


class WebFiles:
    """ASGI app for the web files. Unknown /api/ paths get a JSON 404 instead of a static-file answer."""

    def __init__(self, bundle: WebBundle):
        self.bundle = bundle

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or path.startswith("/api/"):
            await JSONResponse({"detail": "Nicht gefunden."}, status_code=404)(scope, receive, send)
            return
        method = scope.get("method", "GET").upper()
        if method not in ("GET", "HEAD"):
            await PlainTextResponse("Method Not Allowed", status_code=405)(scope, receive, send)
            return
        name = path.lstrip("/") or "index.html"
        served = self.bundle.get(name)
        if served is None:
            await PlainTextResponse("Not Found", status_code=404)(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        compressed = served.gz is not None and _accepts_gzip(headers.get("accept-encoding", ""))
        etag = served.etag[:-1] + '-gz"' if compressed else served.etag
        out = {"Cache-Control": "no-cache", "ETag": etag}
        if served.gz is not None:
            out["Vary"] = "Accept-Encoding"
        if _matches(headers.get("if-none-match", ""), served.etag):
            await Response(status_code=304, headers=out)(scope, receive, send)
            return
        body = served.gz if compressed else served.body
        if compressed:
            out["Content-Encoding"] = "gzip"
        out["Content-Length"] = str(len(body))
        response = Response(content=b"" if method == "HEAD" else body, media_type=served.media_type, headers=out)
        await response(scope, receive, send)


__all__ = ["WebBundle", "WebFiles"]
