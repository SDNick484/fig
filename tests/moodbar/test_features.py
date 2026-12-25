"""The 16 numbers that say what a moodbar is like."""

import numpy as np
import pytest

from fig.moodbar.features import features


def numbers(data: bytes) -> list[float]:
    packed = features(data)
    assert len(packed) == 16 * 4
    values = np.frombuffer(packed, dtype="<f4")
    assert np.isfinite(values).all()
    return [float(value) for value in values]


def test_black_is_finite_and_has_neutral_shares() -> None:
    third = 1 / 3
    assert numbers(bytes(3000)) == pytest.approx(
        [0, 0, 0, 0, 0, 0, third, 0, third, 0, third, 0, 0, 0, 0, 0]
    )


def test_a_single_color() -> None:
    brightness = (255 + 51 + 0) / 3 / 255
    assert numbers(bytes([255, 51, 0]) * 1000) == pytest.approx(
        [1, 0, 0.2, 0, 0, 0, 5 / 6, 0, 1 / 6, 0, 0, 0, brightness, brightness, brightness, 0]
    )


def test_each_value_is_where_it_says() -> None:
    # Red, then white: two columns.
    assert numbers(bytes([255, 0, 0, 255, 255, 255])) == pytest.approx(
        [
            *[1, 0, 0.5, 0.5, 0.5, 0.5],  # mean and spread of red, green, and blue
            *[2 / 3, 1 / 3, 1 / 6, 1 / 6, 1 / 6, 1 / 6],  # and of their shares
            *[0.4, 2 / 3, 14 / 15],  # brightness 1/3 and 1
            2 / 3,  # the step from one to the other
        ]
    )


def test_one_column_has_no_step() -> None:
    assert numbers(bytes([9, 9, 9]))[15] == 0


def test_equal_moodbars_give_equal_bytes() -> None:
    data = bytes(range(256)) * 3
    assert features(data) == features(bytes(bytearray(data)))
    assert features(data) != features(data[::-1])


@pytest.mark.parametrize("data", [b"", b"a", b"ab", b"abcd"])
def test_unusable_data_has_none(data: bytes) -> None:
    assert features(data) == b""
