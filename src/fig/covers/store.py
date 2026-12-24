"""Covers as JPEG files under /data, named by the hash of the image they came from.

The image of a chosen cover is also kept as it was sent, in a folder of its own beside
these, because the JPEG files can be rebuilt from it and it cannot be rebuilt.

The images are untrusted. Only a few formats are parsed, a huge one is refused
before it is decoded, and nothing but the pixels is carried over.
"""

import hashlib
import io
import os
import re
import tempfile
import time
import warnings
from collections.abc import Container
from pathlib import Path

from PIL import Image

from fig.locks import exclusive

SIZES: tuple[int, ...] = (64, 300, 1000)
MOST_BYTES = 30 * 1024 * 1024
MOST_PIXELS = 50_000_000

_FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "BMP")
_HASH = re.compile(r"[0-9a-f]{64}")
_ABANDONED_SECONDS = 3600.0  # a temporary file this old was left by a crash
_ORIENTATION = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}

# Pillow only warns up to twice its limit, so the warning is made an error too.
Image.MAX_IMAGE_PIXELS = MOST_PIXELS
warnings.filterwarnings("error", category=Image.DecompressionBombWarning)

# One image at a time is decoded, in the web server and the job worker together: a large
# one takes hundreds of megabytes. This is how long to wait for the others, in seconds.
DECODE_WAIT = 20.0


class BadImage(Exception):
    """The data is not an image that fig will use."""


def _draft(image: Image.Image) -> None:
    """Let a large JPEG be decoded at a fraction of its size."""
    ratio = max(SIZES) / max(image.size)
    if ratio < 1:
        width, height = (max(1, round(side * ratio)) for side in image.size)
        image.draft(image.mode, (width, height))


def _plain(image: Image.Image) -> Image.Image:
    """The image in 8 bit RGB, or RGBA if any of it may show through."""
    if image.mode.startswith("I"):  # 16 bit grey, which convert() would only clip
        return image.convert("I").point(lambda value: value * (1 / 256)).convert("RGB")
    return image.convert("RGBA" if image.has_transparency_data else "RGB")


def _decode(data: bytes) -> Image.Image:
    """The first frame, upright, on white, in RGB, and no larger than the largest size."""
    try:
        with Image.open(io.BytesIO(data), formats=_FORMATS) as source:
            if source.width * source.height > MOST_PIXELS:
                raise BadImage("too many pixels")
            _draft(source)
            source.load()
            try:
                turn = _ORIENTATION.get(source.getexif().get(0x0112, 1))
            except Exception:  # broken EXIF says nothing about the pixels
                turn = None
            image = _plain(source)
        image.thumbnail((max(SIZES), max(SIZES)), Image.Resampling.LANCZOS)
        if turn is not None:
            image = image.transpose(turn)
        if image.mode == "RGBA":
            white = Image.new("RGBA", image.size, "white")
            image = Image.alpha_composite(white, image).convert("RGB")
    except (BadImage, MemoryError):
        raise
    except Exception as error:  # a damaged image can make a parser raise anything
        raise BadImage("damaged or unknown image") from error
    image.info = {}  # otherwise a comment or a color profile is written out again
    return image


def _write(path: Path, image: Image.Image) -> None:
    """Under a temporary name first, so that a reader never sees part of a file."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            image.save(file, "JPEG", quality=85)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


class CoverStore:
    def __init__(self, root: Path, music_dir: Path) -> None:
        """`root` holds the stored covers. The library in `music_dir` is only read.

        `root` is directly in the data folder, whose stores all decode in turn.
        """
        self.root = root
        self.originals = root.with_name("chosen-covers")
        self.music_dir = music_dir
        self._decoding = root.parent / "locks" / "decoding.lock"

    def path(self, hash: str, size: int) -> Path:
        if not _HASH.fullmatch(hash):
            raise ValueError("not a cover hash")
        if size not in SIZES:
            raise ValueError("not a cover size")
        return self.root / hash[:2] / f"{hash}-{size}.jpg"

    def has(self, hash: str) -> bool:
        return all(self.path(hash, size).is_file() for size in SIZES)

    def put(self, data: bytes) -> str:
        """Store the image in every size and return its hash. Raises BadImage.

        None is enlarged. The same data is decoded and stored only once. Raises
        fig.locks.Busy, which says nothing about the image, if its turn does not come.
        """
        if len(data) > MOST_BYTES:
            raise BadImage("too large a file")
        hash = hashlib.sha256(data).hexdigest()
        if self.has(hash):
            return hash
        with exclusive(self._decoding, DECODE_WAIT):
            if self.has(hash):
                return hash
            image = _decode(data)
            self.path(hash, SIZES[0]).parent.mkdir(parents=True, exist_ok=True)
            for size in sorted(SIZES, reverse=True):
                image.thumbnail((size, size), Image.Resampling.LANCZOS)
                _write(self.path(hash, size), image)
        return hash

    def original(self, hash: str) -> Path:
        """Where the image of a chosen cover is kept as it was sent."""
        if not _HASH.fullmatch(hash):
            raise ValueError("not a cover hash")
        return self.originals / hash

    def write_original(self, data: bytes) -> Path:
        """Write an image under a temporary name. See keep_original()."""
        self.originals.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=self.originals, suffix=".tmp")
        temporary = Path(name)
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        return temporary

    def keep_original(self, temporary: Path, hash: str) -> None:
        """Give it its name, safe from a power cut. Call it holding the database's write lock."""
        os.replace(temporary, self.original(hash))
        folder = os.open(self.originals, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)

    def delete_originals_except(self, used: Container[str]) -> None:
        """Delete the others, and what a crash left. Call it holding the database's write lock."""
        if not self.originals.is_dir():
            return
        for path in self.originals.iterdir():
            if _HASH.fullmatch(path.name):
                unused = path.name not in used
            else:
                unused = (
                    path.suffix == ".tmp"
                    and path.stat().st_mtime < time.time() - _ABANDONED_SECONDS
                )
            if unused:
                path.unlink(missing_ok=True)

    def restore(self, hash: str) -> bool:
        """True if the cover is stored, if need be after rebuilding it from its original."""
        if self.has(hash):
            return True
        try:
            return self.put(self.original(hash).read_bytes()) == hash
        except (OSError, BadImage):
            return False
