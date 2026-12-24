"""Small images made for the cover tests."""

import io

from PIL import Image

RED, GREEN, BLUE = (200, 20, 20), (20, 160, 20), (20, 20, 200)


def picture(
    color: object = RED,
    size: tuple[int, int] = (80, 80),
    format: str = "PNG",
    mode: str = "RGB",
    **save: object,
) -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, format, **save)  # type: ignore[arg-type]
    return out.getvalue()
