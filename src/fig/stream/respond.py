"""Answer a request for audio from an open file, a piece at a time."""

import errno
import logging
import re
from email.utils import formatdate

import anyio
import anyio.to_thread
from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from fig.errors import error_response
from fig.stream.files import OpenFile

log = logging.getLogger(__name__)

CHUNK = 256 * 1024
# Opening, reading, and closing files happens in threads. They have a limit of their own, so
# that a share that hangs does not take the threads of the rest of the API.
FILE_THREADS = anyio.CapacityLimiter(16)

_RANGE = re.compile(r"\s*([0-9]{0,30})\s*-\s*([0-9]{0,30})\s*", re.ASCII)


class BadRange(Exception):
    """The range is malformed, or none of it is in the file."""


def parse_range(header: str, size: int) -> tuple[int, int] | None:
    """The first byte, and the one after the last. None asks for the whole file.

    That is the answer to other units and to several ranges at once, which the standard
    allows and no player needs. Raises BadRange.
    """
    unit, equals, ranges = header.partition("=")
    if unit.strip().lower() != "bytes" or not equals or "," in ranges:
        return None
    match = _RANGE.fullmatch(ranges)
    if match is None or match.group(1, 2) == ("", ""):
        raise BadRange
    first, last = match.groups()
    if not first:
        start, end = max(size - int(last), 0), size
    else:
        start, end = int(first), min(int(last) + 1, size) if last else size
    if start >= end:
        raise BadRange
    return start, end


class AudioResponse(Response):
    """Closes the file when it is done, when the client goes away, and after any error."""

    def __init__(self, file: OpenFile, mime: str) -> None:
        self.file = file
        super().__init__(
            media_type=mime,
            headers={
                "Accept-Ranges": "bytes",
                "Cache-Control": "private, max-age=3600",
                "Content-Length": str(file.size),
                "ETag": f'"{file.size:x}-{file.mtime_ns:x}"',
                "Last-Modified": formatdate(file.mtime_ns // 1_000_000_000, usegmt=True),
            },
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        error: Exception | None = None
        try:
            async with anyio.create_task_group() as group:

                async def stop_when_gone() -> None:
                    while (await receive())["type"] != "http.disconnect":
                        pass
                    group.cancel_scope.cancel()

                group.start_soon(stop_when_gone)
                try:
                    await self._answer(scope, receive, send)
                except Exception as problem:  # the group would wrap it
                    error = problem
                group.cancel_scope.cancel()
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(self.file.close, limiter=FILE_THREADS)
        if error is not None:
            raise error

    async def _answer(self, scope: Scope, receive: Receive, send: Send) -> None:
        head = scope["method"] == "HEAD"
        start, end = 0, self.file.size
        wanted = None if head else self._wanted_range(Headers(scope=scope))
        if wanted is not None:
            try:
                part = parse_range(wanted, self.file.size)
            except BadRange:
                response = error_response(
                    416,
                    "bad_range",
                    "The file has no such range",
                    {"Accept-Ranges": "bytes", "Content-Range": f"bytes */{self.file.size}"},
                )
                await response(scope, receive, send)
                return
            if part is not None:
                start, end = part
                self.status_code = 206
                self.headers["Content-Range"] = f"bytes {start}-{end - 1}/{self.file.size}"
                self.headers["Content-Length"] = str(end - start)

        # Read before the headers go out, so that a file that opens and cannot be read is
        # an error the player understands. It asks for one byte to find out.
        data = b""
        if start < end and not head:
            try:
                data = await self._read(start, end)
            except OSError as error:
                log.warning("an audio file could not be read: %s", error.strerror)
                message = "The music library cannot be read right now"
                await error_response(503, "library_unavailable", message)(scope, receive, send)
                return
        await send(
            {
                "type": "http.response.start",
                "status": self.status_code,
                "headers": self.raw_headers,
            }
        )
        if not data:
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return
        while True:
            start += len(data)
            await send({"type": "http.response.body", "body": data, "more_body": start < end})
            if start >= end:
                return
            # An error here cuts the connection, and the player asks for the rest again.
            data = await self._read(start, end)

    def _wanted_range(self, headers: Headers) -> str | None:
        """The Range header, unless If-Range names another version of the file."""
        ranges = headers.getlist("range")
        if not ranges:
            return None
        version = headers.get("if-range")
        if version is not None and version not in (
            self.headers["ETag"],
            self.headers["Last-Modified"],
        ):
            return None
        return ",".join(ranges)

    async def _read(self, start: int, end: int) -> bytes:
        length = min(CHUNK, end - start)
        data = await anyio.to_thread.run_sync(self.file.read, length, start, limiter=FILE_THREADS)
        if not data:
            raise OSError(errno.EIO, "the file became shorter while it was sent")
        return data
