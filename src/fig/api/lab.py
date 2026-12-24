"""Tones for the playback lab page at /lab/playback.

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


def _make(target: Path, frequency: int, seconds: int) -> None:
    # PCM, because an encoder pads the ends and that would be heard as a gap.
    partial = target.with_name(f"partial-{target.name}")
    tone = f"sine=frequency={frequency}:sample_rate=44100"
    try:
        # ffmpeg comes from PATH, and every argument is fixed here or is our own path.
        subprocess.run(  # noqa: S603
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", tone,  # noqa: S607
             "-t", str(seconds), "-c:a", "pcm_s16le", f"file:{partial}"],
            check=True,
            capture_output=True,
            timeout=30,
        )  # fmt: skip
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def _tone(folder: Path, name: str) -> Path:
    target = folder / name
    with _lock:
        if not target.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            _make(target, *TONES[name])
    return target


@router.get("/api/lab/tones/{name}")
def tone(name: str, request: Request) -> FileResponse:
    if name not in TONES:
        raise ApiError(404, "not_found", "No such tone")
    try:
        path = _tone(request.app.state.settings.data_dir / "cache" / "lab", name)
    except (OSError, subprocess.SubprocessError):
        log.exception("Could not make the tone %s", name)
        raise ApiError(503, "lab_unavailable", "The tones could not be made") from None
    # Never from the browser's cache: the lab tests what happens without the network.
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})
