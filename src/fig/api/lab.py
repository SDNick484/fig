"""Tones for the playback lab page at /lab/playback, and the maker of all lab sounds.

They are made with ffmpeg at the first request, not at startup, so a slow or
missing ffmpeg never delays or stops the app.
"""

import logging
import subprocess
import threading
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from fig.errors import ApiError

router = APIRouter()
log = logging.getLogger(__name__)

# Name to pitch in Hz and length in seconds. The split tone is one 20 second tone
# in two files: a whole number of cycles fits each half, so a correct player
# joins them without a sound, and anything heard at the join is the player.
TONES = {
    "low.wav": (330, 20),
    "middle.wav": (495, 20),
    "high.wav": (740, 20),
    "split-1.wav": (440, 10),
    "split-2.wav": (440, 10),
}
_lock = threading.Lock()


def _make(target: Path, source: str, seconds: int, options: tuple[str, ...]) -> None:
    partial = target.with_name(f"partial-{target.name}")
    try:
        # ffmpeg comes from PATH, and every argument is fixed in the code or is our own path.
        subprocess.run(  # noqa: S603
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", source,  # noqa: S607
             "-t", str(seconds), *options, f"file:{partial}"],
            check=True,
            capture_output=True,
            timeout=30,
        )  # fmt: skip
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def lab_file(
    data_dir: Path, name: str, source: str, seconds: int, options: tuple[str, ...]
) -> Path:
    """The sound with this name, made by the first request that needs it."""
    folder = data_dir / "cache" / "lab"
    target = folder / name
    try:
        with _lock:
            if not target.is_file():
                folder.mkdir(parents=True, exist_ok=True)
                _make(target, source, seconds, options)
    except (OSError, subprocess.SubprocessError):
        log.exception("Could not make the sound %s", name)
        raise ApiError(503, "lab_unavailable", "The tones could not be made") from None
    return target


@router.get("/api/lab/tones/{name}")
def tone(name: str, request: Request) -> FileResponse:
    if name not in TONES:
        raise ApiError(404, "not_found", "No such tone")
    frequency, seconds = TONES[name]
    source = f"sine=frequency={frequency}:sample_rate=44100"
    # PCM, because an encoder pads the ends and that would be heard as a gap.
    path = lab_file(
        request.app.state.settings.data_dir, name, source, seconds, ("-c:a", "pcm_s16le")
    )
    # Never from the browser's cache: the lab tests what happens without the network.
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})
