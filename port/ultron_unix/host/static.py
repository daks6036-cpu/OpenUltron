"""Serving the built web UI, with cache headers that match how it is built.

Vite emits content-hashed filenames under ``assets/`` (safe to cache forever)
and a single ``index.html`` that must never be cached (it points at the current
hashes). Anything that is not a file is an SPA route and gets ``index.html``,
which is why a deep link to a conversation survives a reload.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path

from ultron_unix import paths
from ultron_unix.host.constants import RESERVED_PATHS

IMMUTABLE = "public, max-age=31536000, immutable"
NO_STORE = "no-store, must-revalidate"
BRIEF = "public, max-age=3600"


def candidates() -> list[Path]:
    """Where a built frontend may live, in priority order."""
    here = Path(__file__).resolve()
    repo_root = here.parents[3]  # port/ultron_unix/host/static.py -> repo root
    found = [
        paths.config_dir() / "frontend",
        paths.data_dir() / "frontend",
        repo_root / "frontend" / "dist",
        Path("/usr/share/ultron/frontend"),
        Path("/usr/local/share/ultron/frontend"),
        Path("/opt/ultron/frontend"),
        Path.cwd() / "frontend" / "dist",
    ]
    return found


def resolve_frontend(explicit: Path | None = None) -> Path | None:
    """The first directory that actually contains a built ``index.html``."""
    for candidate in ([explicit] if explicit else []) + candidates():
        if candidate and (Path(candidate) / "index.html").is_file():
            return Path(candidate)
    return None


def content_type_for(path: Path) -> str:
    guessed, _encoding = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def cache_control_for(relative: str) -> str:
    """Hashed assets are immutable, the shell is not, everything else is brief."""
    if relative == "index.html":
        return NO_STORE
    if relative.startswith("assets/") or "." in Path(relative).stem and "-" in Path(relative).stem:
        return IMMUTABLE
    return BRIEF


class FrontendFiles:
    """Reads files out of the frontend directory without escaping it."""

    def __init__(self, dist: Path) -> None:
        self.dist = Path(dist).resolve()
        self._index: tuple[float, bytes] | None = None

    def file_for(self, url_path: str) -> Path | None:
        """Map a URL path to a file inside the dist directory, or None."""
        relative = url_path.lstrip("/")
        if not relative or relative.endswith("/"):
            return None
        candidate = (self.dist / relative).resolve()
        try:
            inside = candidate.is_relative_to(self.dist)
        except AttributeError:  # Python < 3.9 safety net
            inside = str(candidate).startswith(str(self.dist))
        if not inside or not candidate.is_file():
            return None
        return candidate

    def index(self) -> bytes:
        """The SPA shell, re-read only when the file changes on disk."""
        index_path = self.dist / "index.html"
        try:
            mtime = index_path.stat().st_mtime
        except OSError:
            return b"<!doctype html><title>Ultron</title><p>Web UI not built.</p>"
        if self._index is None or self._index[0] != mtime:
            self._index = (mtime, index_path.read_bytes())
        return self._index[1]


class SpaFallback:
    """ASGI middleware: serve UI files, fall back to index.html for SPA routes.

    Runs *outside* the API app, so it only answers requests that are clearly
    for the browser: GET/HEAD, not under a reserved API prefix, and not asking
    for JSON. A 404 from the API is only rewritten when the client accepts HTML.
    """

    def __init__(self, app, *, dist: Path) -> None:  # noqa: ANN001 - ASGI app
        self.app = app
        self.files = FrontendFiles(dist)

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = (scope.get("method") or "GET").upper()
        path = scope.get("path") or "/"
        if method not in ("GET", "HEAD") or self._reserved(path):
            await self.app(scope, receive, send)
            return

        head_only = method == "HEAD"
        file_path = self.files.file_for(path)
        if file_path is None and Path(path).suffix:
            # A missing file with an extension is a broken link, not an SPA
            # route: answer 404 instead of pretending index.html is a .js file.
            await self.app(scope, receive, send)
            return
        if file_path is not None:
            await self._send_file(file_path, path.lstrip("/"), send, head_only)
            return

        if not self._wants_html(scope):
            await self.app(scope, receive, send)
            return

        buffered: list[dict] = []

        async def capture(message: dict) -> None:
            buffered.append(message)

        await self.app(scope, receive, capture)
        if buffered and buffered[0].get("status") == 404:
            await self._send_index(send, head_only)
            return
        for message in buffered:
            await send(message)

    @staticmethod
    def _reserved(path: str) -> bool:
        return any(path.startswith(prefix) for prefix in RESERVED_PATHS)

    @staticmethod
    def _wants_html(scope) -> bool:  # noqa: ANN001
        accept = ""
        for key, value in scope.get("headers") or []:
            if key.lower() == b"accept":
                accept = value.decode("latin-1")
                break
        return "text/html" in accept or accept in ("", "*/*")

    async def _send_file(self, path: Path, relative: str, send, head_only: bool) -> None:  # noqa: ANN001
        body = path.read_bytes()
        headers = [
            (b"content-type", content_type_for(path).encode("latin-1")),
            (b"content-length", str(len(body)).encode("latin-1")),
            (b"cache-control", cache_control_for(relative).encode("latin-1")),
        ]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": b"" if head_only else body})

    async def _send_index(self, send, head_only: bool) -> None:  # noqa: ANN001
        body = self.files.index()
        headers = [
            (b"content-type", b"text/html; charset=utf-8"),
            (b"content-length", str(len(body)).encode("latin-1")),
            (b"cache-control", NO_STORE.encode("latin-1")),
        ]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": b"" if head_only else body})


def install_assets(app, settings) -> None:  # noqa: ANN001
    """Mount ``/assets`` with immutable caching when a build is present."""
    if not settings.frontend_dir:
        return
    assets = Path(settings.frontend_dir) / "assets"
    if not assets.is_dir():
        return
    from starlette.staticfiles import StaticFiles

    class _ImmutableFiles(StaticFiles):
        async def get_response(self, path, scope):  # noqa: ANN001, ANN201
            response = await super().get_response(path, scope)
            response.headers["cache-control"] = IMMUTABLE
            return response

    app.mount("/assets", _ImmutableFiles(directory=str(assets)), name="frontend-assets")


__all__ = [
    "BRIEF",
    "IMMUTABLE",
    "NO_STORE",
    "FrontendFiles",
    "SpaFallback",
    "cache_control_for",
    "candidates",
    "content_type_for",
    "install_assets",
    "resolve_frontend",
]
