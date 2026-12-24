"""Turns a track into a moodbar: 1000 colors of 3 bytes, from start to end.

A numpy port of src/engine/gstfastspectrum.cpp and src/moodbar/moodbarbuilder.cpp
of the Strawberry Music Player, commit 2bc1a0c94.

gstfastspectrum.cpp:
    Copyright (C) <1999> Erik Walthinsen <omega@cse.ogi.edu>
                  <2006,2011> Stefan Kost <ensonic@users.sf.net>
                  <2007-2009> Sebastian Dröge <sebastian.droege@collabora.co.uk>
                  <2018-2024> Jonas Kvinge <jonas@jkvinge.net>
    GNU Library General Public License, version 2 or (at your option) any later version.

moodbarbuilder.cpp:
    This file was part of Clementine.
    Copyright 2014, David Sansome <me@davidsansome.com>
    Copyright 2019-2026, Jonas Kvinge <jonas@jkvinge.net>
    GNU General Public License, version 3 or (at your option) any later version.

The result is byte for byte that of the C++, apart from the rounding of its FFT
library. So everything is in 64-bit floats, and sums are made in the order of the
C++: with `_total`, because numpy's and Python's own `sum` round differently.
"""

from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from fig.moodbar.decode import decode_mono

COLUMNS = 1000
_BINS = 128
_FFT_SIZE = 2 * _BINS - 2
# The upper edges of the Bark bands, in Hz. The last band has no upper edge.
# fmt: off
_BARK_BANDS = (100, 200, 300, 400, 510, 630, 770, 920, 1080, 1270, 1480, 1720, 2000, 2320,
               2700, 3150, 3700, 4400, 5300, 6400, 7700, 9500, 12000, 15500)
# fmt: on
_BANDS_PER_COLOR = len(_BARK_BANDS) // 3

type _Floats = NDArray[np.float64]


def _total(values: _Floats) -> _Floats:
    """The sum over the first axis, strictly from first to last."""
    result: _Floats = np.add.accumulate(values, axis=0)[-1]
    return result


def _band_of_each_bin(sample_rate: int) -> list[int]:
    bands = []
    band = 0
    for i in range(_BINS):
        frequency = ((sample_rate // 2) * i + sample_rate // 4) // _BINS
        # At most one step per bin, so at high rates the low bins do not match the table.
        if band < len(_BARK_BANDS) - 1 and frequency >= _BARK_BANDS[band]:
            band += 1
        bands.append(band)
    return bands


def _normalize(values: _Floats) -> _Floats:
    """Stretch one color to 0 to 1, between the typical low and high values."""
    inner = values[(values != values.min()) & (values != values.max())]

    def mean(chosen: _Floats) -> float:
        return float(_total(chosen)) / len(chosen) if len(chosen) else average

    average = float(_total(inner / len(values))) if len(inner) else 0.0
    above = inner > average
    high, low = mean(inner[above]), mean(inner[~above])
    highest, lowest = mean(inner[inner > high]), mean(inner[inner < low])

    # The order of the arguments decides what happens to NaN, as in C++.
    bottom = max(average + (low - average) * 2, lowest)
    top = min(average + (high - average) * 2, highest)
    scaled = np.clip((values - bottom) / ((top - bottom) or 1.0), 0.0, 1.0)
    return np.where(np.isfinite(values), scaled, 0.0)


class MoodbarBuilder:
    """Takes mono samples in blocks of any size. `finish` gives the moodbar."""

    def __init__(self, sample_rate: int) -> None:
        if sample_rate < 10:
            raise ValueError(f"impossible sample rate: {sample_rate}")
        self._bands = _band_of_each_bin(sample_rate)
        # An interval is 100 ms. The tenths that do not fit are saved up for a longer one.
        self._interval, self._tenths = divmod(sample_rate, 10)
        self._length = self._interval
        self._saved_tenths = 0
        # The last _FFT_SIZE samples before the current interval, then its samples so far.
        self._samples = np.zeros(_FFT_SIZE, np.float32)
        self._frames: list[_Floats] = []

    def add(self, samples: NDArray[np.float32]) -> None:
        self._samples = np.concatenate([self._samples, samples])
        start = _FFT_SIZE
        powers = []
        while start + self._length <= len(self._samples):
            powers.append(self._power(start, start + self._length))
            start += self._length
            self._next_length()
        self._samples = self._samples[start - _FFT_SIZE :].copy()
        if powers:
            self._frames.append(self._colors(np.array(powers)))

    def _next_length(self) -> None:
        self._length = self._interval
        if self._saved_tenths >= 10:
            self._saved_tenths -= 10
            self._length += 1
        self._saved_tenths += self._tenths

    def _power(self, start: int, end: int) -> _Floats:
        """The mean power in each bin, over the whole FFT blocks of one interval."""
        blocks = (end - start) // _FFT_SIZE
        if blocks:
            end = start + blocks * _FFT_SIZE
        else:  # a very low rate: reach back into the interval before
            blocks, start = 1, end - _FFT_SIZE
        # numpy transforms 32-bit input in 32 bits, so convert it first.
        samples = self._samples[start:end].astype(np.float64).reshape(blocks, _FFT_SIZE)
        with np.errstate(invalid="ignore"):
            spectrum = np.fft.rfft(samples)
            power = (spectrum.real**2 + spectrum.imag**2) / _FFT_SIZE**2
            return _total(power) / blocks

    def _colors(self, powers: _Floats) -> _Floats:
        """Red, green, and blue for each interval, not yet normalized."""
        bands = np.zeros((len(_BARK_BANDS), len(powers)))
        for bin_, band in enumerate(self._bands):
            bands[band] += powers[:, bin_]
        thirds = (bands * bands).reshape(3, _BANDS_PER_COLOR, len(powers))
        return np.sqrt(np.stack([_total(third) for third in thirds], axis=1))

    def frames(self) -> _Floats:
        """One row of red, green, and blue for each interval so far."""
        return np.concatenate([np.empty((0, 3)), *self._frames])

    def finish(self) -> bytes:
        """The moodbar, or nothing when there was less than one interval."""
        frames = self.frames()
        count = len(frames)
        if count == 0:
            return b""
        with np.errstate(invalid="ignore"):
            colors = np.stack([_normalize(color) for color in frames.T], axis=1) * 255
        columns = np.empty((COLUMNS, 3))
        for i in range(COLUMNS):
            start = i * count // COLUMNS
            end = max((i + 1) * count // COLUMNS, start + 1)
            columns[i] = _total(colors[start:end]) / (end - start)
        # C++ leaves the cast of NaN open. It gives 0 on x86-64.
        return np.nan_to_num(columns, nan=0.0).astype(np.uint8).tobytes()


def build_moodbar(path: Path, sample_rate: int, pause: Callable[[], None] = lambda: None) -> bytes:
    """The moodbar of a file: 3000 bytes, or none when it is shorter than 100 ms.

    `sample_rate` is the file's own. `pause` is called after every 10 seconds of
    sound, and may block or raise. Raises DecodeError when the file cannot be
    decoded to its end.
    """
    builder = MoodbarBuilder(sample_rate)
    with closing(decode_mono(path, sample_rate)) as blocks:
        for block in blocks:
            builder.add(block)
            pause()
    return builder.finish()
