import io
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image, JpegImagePlugin

from fig.covers import store as store_module
from fig.covers.store import MOST_BYTES, SIZES, BadImage, CoverStore
from fig.locks import Busy, exclusive
from tests.covers.images import BLUE, GREEN, RED, picture
from tests.processes import Start


def opened(store: CoverStore, hash: str, size: int = 1000) -> Image.Image:
    image = Image.open(store.path(hash, size))
    image.load()
    return image


def pixel(image: Image.Image, at: tuple[int, int] | None = None) -> tuple[int, ...]:
    return image.getpixel(at or (image.width // 2, image.height // 2))  # type: ignore[return-value]


def near(found: tuple[int, ...], wanted: tuple[int, ...]) -> bool:
    return all(abs(a - b) <= 12 for a, b in zip(found, wanted, strict=True))


def files(store: CoverStore) -> list[Path]:
    return sorted(path for path in store.root.rglob("*") if path.is_file())


def test_put_writes_three_jpegs_in_a_folder_by_hash(store: CoverStore) -> None:
    hash = store.put(picture(size=(2000, 1500)))
    assert [opened(store, hash, size).size for size in SIZES] == [(64, 48), (300, 225), (1000, 750)]
    assert {opened(store, hash, size).format for size in SIZES} == {"JPEG"}
    assert files(store) == sorted(store.path(hash, size) for size in SIZES)  # no temporary ones
    assert store.path(hash, 64).parent == store.root / hash[:2]


def test_a_small_image_is_never_enlarged(store: CoverStore) -> None:
    hash = store.put(picture(size=(40, 30)))
    assert {opened(store, hash, size).size for size in SIZES} == {(40, 30)}


def test_the_same_image_is_decoded_and_stored_once(
    store: CoverStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = picture()
    hash = store.put(data)
    monkeypatch.setattr(store_module, "_decode", lambda data: pytest.fail("decoded again"))
    assert store.put(data) == hash
    assert len(files(store)) == 3


def test_a_missing_size_is_written_again(store: CoverStore) -> None:
    hash = store.put(picture())
    store.path(hash, 300).unlink()
    assert not store.has(hash)
    store.put(picture())
    assert store.has(hash)


def test_the_same_image_put_at_once_is_safe(store: CoverStore) -> None:
    data = picture(size=(1200, 1200))
    with ThreadPoolExecutor(max_workers=8) as pool:
        hashes = set(pool.map(lambda _: store.put(data), range(16)))
    assert len(hashes) == 1
    assert len(files(store)) == 3


@pytest.mark.parametrize("hash", ["", "../../etc/passwd", "A" * 64, "0" * 63, "0" * 64 + "\n"])
def test_only_a_hash_becomes_a_path(store: CoverStore, hash: str) -> None:
    with pytest.raises(ValueError):
        store.path(hash, 64)


def test_only_the_three_sizes_have_paths(store: CoverStore) -> None:
    with pytest.raises(ValueError):
        store.path("0" * 64, 100)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not an image",
        picture(size=(300, 300), format="JPEG")[:-200],
        picture(size=(300, 300))[:60],
        picture(format="TIFF"),  # a format fig does not parse
        picture(format="JPEG") + bytes(MOST_BYTES),
    ],
    ids=["empty", "text", "cut-jpeg", "cut-png", "tiff", "huge-file"],
)
def test_a_bad_image_is_refused_and_leaves_nothing(store: CoverStore, data: bytes) -> None:
    with pytest.raises(BadImage):
        store.put(data)
    assert not store.root.exists() or files(store) == []


@pytest.mark.parametrize("size", [(8000, 6300), (10100, 10000)], ids=["over", "over-twice"])
def test_over_50_megapixels_is_refused_before_decoding(
    store: CoverStore, monkeypatch: pytest.MonkeyPatch, size: tuple[int, int]
) -> None:
    data = picture(0, size=size, mode="1")
    monkeypatch.setattr(Image.Image, "load", lambda self: pytest.fail("decoded"))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the refusal must not depend on the tests' filter
        with pytest.raises(BadImage):
            store.put(data)
    assert Image.MAX_IMAGE_PIXELS == 50_000_000


def test_a_large_jpeg_is_decoded_at_a_reduced_size(
    store: CoverStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoded: list[tuple[int, int]] = []
    original = JpegImagePlugin.JpegImageFile.draft

    def draft(self: JpegImagePlugin.JpegImageFile, mode: str, size: tuple[int, int]) -> object:
        result = original(self, mode, size)
        decoded.append(self.size)
        return result

    monkeypatch.setattr(JpegImagePlugin.JpegImageFile, "draft", draft)
    hash = store.put(picture(size=(4000, 2000), format="JPEG"))
    assert decoded[0] == (1000, 500)  # not 4000 x 2000
    assert opened(store, hash).size == (1000, 500)


@pytest.mark.parametrize("format", ["GIF", "WEBP", "PNG"])
def test_an_animation_gives_its_first_frame(store: CoverStore, format: str) -> None:
    second = Image.new("RGB", (50, 50), BLUE)
    data = picture(RED, (50, 50), format, save_all=True, append_images=[second], duration=100)
    assert near(pixel(opened(store, store.put(data))), RED)


def test_cmyk(store: CoverStore) -> None:
    data = picture((0, 255, 255, 0), format="JPEG", mode="CMYK")
    image = opened(store, store.put(data))
    assert image.mode == "RGB"
    assert near(pixel(image), (255, 0, 0))


def test_palette(store: CoverStore) -> None:
    out = io.BytesIO()
    Image.new("RGB", (50, 50), GREEN).convert("P", palette=Image.Palette.ADAPTIVE).save(out, "PNG")
    image = opened(store, store.put(out.getvalue()))
    assert image.mode == "RGB"
    assert near(pixel(image), GREEN)


def test_16_bit_grey_keeps_its_brightness(store: CoverStore) -> None:
    data = picture(0x4000, mode="I;16")
    assert near(pixel(opened(store, store.put(data))), (64, 64, 64))


@pytest.mark.parametrize(
    "data",
    [
        picture((0, 0, 0, 0), mode="RGBA"),
        picture((0, 0), mode="LA"),
        picture(0, mode="P", transparency=0),
        picture((200, 20, 20), transparency=(200, 20, 20)),
    ],
    ids=["rgba", "grey-alpha", "palette", "color-key"],
)
def test_transparency_is_flattened_on_white(store: CoverStore, data: bytes) -> None:
    assert near(pixel(opened(store, store.put(data))), (255, 255, 255))


def test_the_exif_orientation_is_applied_and_metadata_is_stripped(store: CoverStore) -> None:
    image = Image.new("RGB", (80, 40), RED)
    image.paste(BLUE, (40, 0, 80, 40))
    exif = Image.Exif()
    exif[0x0112] = 6  # turn a quarter clockwise
    exif[0x010F] = "A camera"
    out = io.BytesIO()
    image.save(out, "JPEG", exif=exif, comment=b"a comment", icc_profile=b"profile" * 20)
    stored = opened(store, store.put(out.getvalue()))
    assert stored.size == (40, 80)
    assert near(pixel(stored, (20, 10)), RED)
    assert near(pixel(stored, (20, 70)), BLUE)
    assert not {"exif", "comment", "icc_profile"} & set(stored.info)


# Says when it begins and ends to decode, and stays a while in between if it is alone.
DECODE = """
import io, os, sys, time
from pathlib import Path
from PIL import Image
from fig.covers import store

root, log, color = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
events = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
original = store._decode

def decode(data):
    os.write(events, b"begin\\n")
    end = time.monotonic() + 0.3
    while time.monotonic() < end and Path(log).read_text().count("begin") < 2:
        time.sleep(0.005)
    try:
        return original(data)
    finally:
        os.write(events, b"end\\n")

store._decode = decode
out = io.BytesIO()
Image.new("RGB", (3000, 3000), color).save(out, "PNG")
print("ready", flush=True)
sys.stdin.readline()
print(store.CoverStore(root, root).put(out.getvalue()), flush=True)
"""


def test_two_processes_decode_one_after_the_other(start: Start, tmp_path: Path) -> None:
    log = tmp_path / "events"
    roots = tmp_path / "covers", tmp_path / "wiki-thumbnails"  # stores of one data folder
    processes = [
        start(DECODE, root, log, color) for root, color in zip(roots, ("red", "blue"), strict=True)
    ]
    assert [process.hear() for process in processes] == ["ready", "ready"]
    for process in processes:
        process.tell()
    hashes = [process.hear() for process in processes]
    assert all(CoverStore(root, root).has(h) for root, h in zip(roots, hashes, strict=True))
    assert log.read_text().split() == ["begin", "end", "begin", "end"]


def test_an_image_whose_turn_does_not_come_is_not_a_bad_one(
    store: CoverStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_module, "DECODE_WAIT", 0.02)
    with exclusive(store._decoding, 0), pytest.raises(Busy):
        store.put(picture())
    store.put(picture())
