"""Serve the built frontend for whatever no route matched, outside /api."""

from pathlib import Path

from starlette.responses import FileResponse
from starlette.types import ASGIApp, Receive, Scope, Send

# The icons and the manifest, by suffix. A missing one is not a page of the app.
HOME_SCREEN = {
    ".ico": None,
    ".png": "image/png",
    ".svg": "image/svg+xml",
    # Not every system's list of types knows this one.
    ".webmanifest": "application/manifest+json",
}


class Frontend:
    def __init__(self, web_dir: Path | None, not_found: ASGIApp) -> None:
        self.web_dir = web_dir
        self.not_found = not_found

    def _find(self, path: str) -> FileResponse | None:
        if self.web_dir is None or path == "/api" or path.startswith("/api/"):
            return None
        root = self.web_dir.resolve()
        index = root / "index.html"
        if not index.is_file():
            return None
        # A second page, such as lab/playback.html, also answers without its suffix.
        for name in (path, f"{path.rstrip('/')}.html"):
            try:
                file = (root / name.lstrip("/")).resolve()
                found = file != index and file.is_relative_to(root) and file.is_file()
            except (OSError, ValueError):  # a name too long, or with a null byte
                continue
            if found:
                # Files whose names stay the same from one build to the next.
                # The build's own files are in assets/, and named after their content.
                icon = file.parent == root and file.suffix in HOME_SCREEN
                stable = icon or file.suffix == ".html" or file == root / "theme.js"
                headers = {"Cache-Control": "no-cache"} if stable else None
                media_type = HOME_SCREEN.get(file.suffix)
                return FileResponse(file, headers=headers, media_type=media_type)
        if Path(path).suffix in HOME_SCREEN:
            return None
        # Always revalidate the page, so a new build is picked up.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in ("GET", "HEAD"):
            response = self._find(scope["path"])
            if response is not None:
                await response(scope, receive, send)
                return
        await self.not_found(scope, receive, send)
