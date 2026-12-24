import os
from pathlib import Path

import pytest

from fig.stream.cache import KEEP_SECONDS, Key, TranscodeCache

START = 1_700_000_000.0
SIZE = 100


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return tmp_path / "transcodes"


def key(number: int) -> Key:
    return Key(number, 1000, 5)


def add(cache: TranscodeCache, *numbers: int, size: int = SIZE) -> None:
    for number in numbers:
        part = cache.part(key(number))
        part.write_bytes(bytes([number]) * size)
        cache.add(key(number), part)


def there(folder: Path) -> list[int]:
    return sorted(int(file.name.split("-")[0]) for file in folder.iterdir())


def test_the_key_holds_the_size_and_the_time(folder: Path, clock: Clock) -> None:
    cache = TranscodeCache(folder, 1000, clock)
    add(cache, 1)
    assert cache.find(Key(1, 1000, 5)) == SIZE
    assert cache.find(Key(1, 1001, 5)) is None
    assert cache.find(Key(1, 1000, 6)) is None
    assert cache.find(Key(2, 1000, 5)) is None


def test_the_least_recently_used_go_first(folder: Path, clock: Clock) -> None:
    cache = TranscodeCache(folder, 3 * SIZE, clock)
    for number in (1, 2, 3):
        add(cache, number)
        clock.now += 1
    cache.find(key(1))
    clock.now += KEEP_SECONDS
    add(cache, 4)
    assert there(folder) == [1, 3, 4]
    assert cache.find(key(2)) is None


def test_a_file_served_in_the_last_ten_minutes_stays(folder: Path, clock: Clock) -> None:
    cache = TranscodeCache(folder, SIZE, clock)
    add(cache, 1, 2, 3)
    assert there(folder) == [1, 2, 3]  # over the limit
    clock.now += KEEP_SECONDS - 1
    cache.find(key(2))
    add(cache, 4)
    assert there(folder) == [1, 2, 3, 4]
    clock.now += 1
    add(cache, 5)
    assert there(folder) == [2, 4, 5]


def test_a_file_that_is_being_sent_stays_however_long_it_takes(folder: Path, clock: Clock) -> None:
    cache = TranscodeCache(folder, SIZE, clock)
    add(cache, 1)
    first, second = cache.open(key(1)), cache.open(key(1))
    assert first is not None and second is not None
    clock.now += 10 * KEEP_SECONDS
    add(cache, 2)
    first.close()
    first.close()  # counts once
    clock.now += 10 * KEEP_SECONDS
    add(cache, 3)
    assert there(folder) == [1, 3]
    assert second.read(3, 0) == b"\1\1\1"

    second.close()  # and the ten minutes begin now
    clock.now += KEEP_SECONDS - 1
    add(cache, 4)
    assert there(folder) == [1, 3, 4]
    clock.now += 1
    add(cache, 5)
    assert there(folder) == [4, 5]


def test_the_end_of_a_download_brings_the_cache_back_under_its_limit(
    folder: Path, clock: Clock
) -> None:
    cache = TranscodeCache(folder, SIZE, clock)
    add(cache, 1, 2)
    file = cache.open(key(2))
    assert file is not None
    clock.now += KEEP_SECONDS
    file.close()
    assert there(folder) == [2]


def test_a_restart(folder: Path, clock: Clock) -> None:
    cache = TranscodeCache(folder, 1000, clock)
    for number in (1, 2, 3):
        add(cache, number)
        clock.now += 1
    cache.find(key(1))
    before = (folder / key(1).name).stat().st_mtime_ns
    (folder / "9-9-9.m4a.part").write_bytes(b"cut off")
    (folder / "notes.txt").write_text("not ours")

    clock.now += KEEP_SECONDS
    cache = TranscodeCache(folder, 2 * SIZE, clock)  # and a lower limit
    assert {file.name for file in folder.iterdir()} == {key(1).name, key(3).name, "notes.txt"}
    assert cache.find(key(1)) == SIZE
    assert (folder / key(1).name).stat().st_mtime_ns == before  # part of the ETag


def test_a_time_in_the_future_does_not_keep_a_file_for_ever(folder: Path, clock: Clock) -> None:
    add(TranscodeCache(folder, 1000, clock), 1)
    os.utime(folder / key(1).name, (START + 1e6, START))
    cache = TranscodeCache(folder, 0, clock)
    clock.now += KEEP_SECONDS
    add(cache, 2)
    assert there(folder) == [2]


def test_an_emptied_folder(folder: Path, clock: Clock) -> None:
    cache = TranscodeCache(folder, 1000, clock)
    add(cache, 1)
    (folder / key(1).name).unlink()
    assert cache.find(key(1)) is None
    folder.rmdir()
    add(cache, 1)
    assert cache.find(key(1)) == SIZE
