"""Covers as JPEG files under /data, named by the hash of the image they came from.

The images are untrusted. Only a few formats are parsed, a huge one is refused
before it is decoded, and nothing but the pixels is carried over.
"""

import hashlib
import io
import os
import re
import tempfile
import threading
import warnings
from pathlib import Path

from PIL import Image

SIZES: tuple[int, ...] = (64, 300, 1000)
MOST_BYTES = 30 * 1024 * 1024
MOST_PIXELS = 50_000_000

_FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "BMP")
_HASH = re.compile(r"[0-9a-f]{64}")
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

# One image at a time is decoded: a large one takes hundreds of megabytes.
_decoding = threading.Lock()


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
        """`root` holds the stored covers. The library in `music_dir` is only read."""
        self.root = root
        self.music_dir = music_dir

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

        None is enlarged. The same data is decoded and stored only once.
        """
        if len(data) > MOST_BYTES:
            raise BadImage("too large a file")
        hash = hashlib.sha256(data).hexdigest()
        if self.has(hash):
            return hash
        with _decoding:
            if self.has(hash):
                return hash
            image = _decode(data)
            self.path(hash, SIZES[0]).parent.mkdir(parents=True, exist_ok=True)
            for size in sorted(SIZES, reverse=True):
                image.thumbnail((size, size), Image.Resampling.LANCZOS)
                _write(self.path(hash, size), image)
        return hash
