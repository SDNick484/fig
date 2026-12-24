"""A slow, literal translation of Strawberry's moodbar builder, to test fig's against.

Translated from src/engine/gstfastspectrum.cpp and src/moodbar/moodbarbuilder.cpp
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

Keep the names, the order, and the loops of the C++, even where Python has a
shorter way: the point is that a reader can compare the two line by line. It
imports nothing from fig. Three things need care in Python:

- `sum()` corrects rounding errors since 3.12, and C++ does not. Add in a loop.
- C++ divides a double by zero without an error. See `_divide`.
- Python integers do not wrap. Nothing here comes near the C++ limits.
"""

import cmath
import math
from collections.abc import Callable, Sequence

GST_SECOND = 1_000_000_000
INTERVAL = GST_SECOND // 10
BANDS = 128
WIDTH = 1000

# fmt: off
S_BARK_BANDS = [100, 200, 300, 400, 510, 630, 770, 920, 1080, 1270, 1480, 1720, 2000, 2320,
                2700, 3150, 3700, 4400, 5300, 6400, 7700, 9500, 12000, 15500]
# fmt: on
S_BARK_BAND_COUNT = len(S_BARK_BANDS)

Transform = Callable[[list[float]], Sequence[complex]]


def dft(samples: list[float]) -> list[complex]:
    """What fftw_plan_dft_r2c_1d computes, from the definition."""
    n = len(samples)
    turns = [cmath.rect(1.0, -2.0 * math.pi * k / n) for k in range(n)]
    output = []
    for k in range(n // 2 + 1):
        total = 0j
        for j in range(n):
            total += samples[j] * turns[(j * k) % n]
        output.append(total)
    return output


class FastSpectrum:
    """gstfastspectrum.cpp, for 32-bit float input."""

    def __init__(
        self, rate: int, transform: Transform, output_callback: Callable[[list[float], int], None]
    ) -> None:
        self.bands = BANDS
        self.transform = transform
        self.output_callback = output_callback

        # alloc_channel_data. The C++ leaves the ring buffer uninitialized. That is only
        # seen below 2540 Hz, where an interval is shorter than a transform.
        nfft = 2 * self.bands - 2
        self.input_ring_buffer = [0.0] * nfft
        self.spect_magnitude = [0.0] * self.bands

        self.frames_per_interval = INTERVAL * rate // GST_SECOND
        self.frames_todo = self.frames_per_interval
        self.error_per_interval = (INTERVAL * rate) % GST_SECOND
        if self.frames_per_interval == 0:
            self.frames_per_interval = 1
        self.input_pos = 0

        # flush
        self.num_frames = 0
        self.num_fft = 0
        self.accumulated_error = 0

    def run_fft(self, input_pos: int) -> None:
        nfft = 2 * self.bands - 2
        fft_input = [0.0] * nfft
        for i in range(nfft):
            fft_input[i] = self.input_ring_buffer[(input_pos + i) % nfft]

        fft_output = self.transform(fft_input)

        for i in range(self.bands):
            value = fft_output[i].real * fft_output[i].real
            value += fft_output[i].imag * fft_output[i].imag
            value /= nfft * nfft
            self.spect_magnitude[i] += value

    def transform_ip(self, data: Sequence[float]) -> None:
        """One GStreamer buffer."""
        nfft = 2 * self.bands - 2
        position = 0
        size = len(data)
        input_pos = self.input_pos

        while size >= 1:
            fft_todo = nfft - (self.num_frames % nfft)
            msg_todo = self.frames_todo - self.num_frames
            block_size = msg_todo
            if block_size > size:
                block_size = size
            if block_size > fft_todo:
                block_size = fft_todo

            # input_data_mixed_float
            op = input_pos
            for j in range(block_size):
                self.input_ring_buffer[op] = data[position + j]
                op = (op + 1) % nfft

            position += block_size
            size -= block_size
            input_pos = (input_pos + block_size) % nfft
            self.num_frames += block_size

            have_full_interval = self.num_frames == self.frames_todo

            if self.num_frames % nfft == 0 or (have_full_interval and not self.num_fft):
                self.run_fft(input_pos)
                self.num_fft += 1

            if have_full_interval:
                self.frames_todo = self.frames_per_interval
                if self.accumulated_error >= GST_SECOND:
                    self.accumulated_error -= GST_SECOND
                    self.frames_todo += 1
                self.accumulated_error += self.error_per_interval

                for i in range(self.bands):
                    self.spect_magnitude[i] /= float(self.num_fft)
                self.output_callback(self.spect_magnitude, self.bands)
                for i in range(self.bands):
                    self.spect_magnitude[i] = 0.0

                self.num_frames = 0
                self.num_fft = 0

        self.input_pos = input_pos


class Rgb:
    def __init__(self, r: float = 0.0, g: float = 0.0, b: float = 0.0) -> None:
        self.r = r
        self.g = g
        self.b = b


def _divide(a: float, b: float) -> float:
    if b != 0:
        return a / b
    if a == 0 or math.isnan(a):
        return math.nan
    return math.copysign(math.inf, a)


def _std_max(a: float, b: float) -> float:
    return b if a < b else a


def _std_min(a: float, b: float) -> float:
    return b if b < a else a


def _std_clamp(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if high < value:
        return high
    return value


def _uchar(value: float) -> int:
    """static_cast<uchar>(double). For NaN that is undefined, and 0 on x86-64."""
    return 0 if math.isnan(value) else int(value)


class MoodbarBuilder:
    """moodbarbuilder.cpp."""

    def __init__(self, bands: int, rate_hz: int) -> None:
        self.bands = bands
        self.rate_hz = rate_hz
        self.frames: list[Rgb] = []

        self.barkband_table: list[int] = []
        barkband = 0
        for i in range(bands + 1):
            if (
                barkband < S_BARK_BAND_COUNT - 1
                and self.band_frequency(i) >= S_BARK_BANDS[barkband]
            ):
                barkband += 1
            self.barkband_table.append(barkband)

    def band_frequency(self, band: int) -> int:
        return ((self.rate_hz // 2) * band + self.rate_hz // 4) // self.bands

    def add_frame(self, magnitudes: list[float], size: int) -> None:
        if size > len(self.barkband_table):
            return

        bands = [0.0] * S_BARK_BAND_COUNT
        for i in range(size):
            bands[self.barkband_table[i]] += magnitudes[i]

        rgb = [0.0, 0.0, 0.0]
        for i in range(S_BARK_BAND_COUNT):
            rgb[(i * 3) // S_BARK_BAND_COUNT] += bands[i] * bands[i]

        self.frames.append(Rgb(math.sqrt(rgb[0]), math.sqrt(rgb[1]), math.sqrt(rgb[2])))

    @staticmethod
    def normalize(vals: list[Rgb], member: str) -> None:
        mini = getattr(vals[0], member)
        maxi = getattr(vals[0], member)
        for i in range(1, len(vals)):
            value = getattr(vals[i], member)
            if value > maxi:
                maxi = value
            elif value < mini:
                mini = value

        avg = 0.0
        for rgb in vals:
            value = getattr(rgb, member)
            if value != mini and value != maxi:
                avg += value / float(len(vals))

        tu = 0.0
        tb = 0.0
        avgu = 0.0
        avgb = 0.0
        for rgb in vals:
            value = getattr(rgb, member)
            if value != mini and value != maxi:
                if value > avg:
                    avgu += value
                    tu += 1
                else:
                    avgb += value
                    tb += 1
        if tu > 0:
            avgu /= tu
        else:
            avgu = avg
        if tb > 0:
            avgb /= tb
        else:
            avgb = avg

        tu = 0.0
        tb = 0.0
        avguu = 0.0
        avgbb = 0.0
        for rgb in vals:
            value = getattr(rgb, member)
            if value != mini and value != maxi:
                if value > avgu:
                    avguu += value
                    tu += 1
                elif value < avgb:
                    avgbb += value
                    tb += 1
        if tu > 0:
            avguu /= tu
        else:
            avguu = avg
        if tb > 0:
            avgbb /= tb
        else:
            avgbb = avg

        mini = _std_max(avg + (avgb - avg) * 2, avgbb)
        maxi = _std_min(avg + (avgu - avg) * 2, avguu)
        delta = maxi - mini
        if delta == 0:
            delta = 1.0

        for rgb in vals:
            value = getattr(rgb, member)
            if math.isfinite(value):
                value = _std_clamp(_divide(value - mini, delta), 0.0, 1.0)
            else:
                value = 0.0
            setattr(rgb, member, value)

    def finish(self, width: int) -> bytes:
        if not self.frames or width <= 0:
            return b""

        ret = bytearray()

        self.normalize(self.frames, "r")
        self.normalize(self.frames, "g")
        self.normalize(self.frames, "b")

        for i in range(width):
            rgb = Rgb()
            start = i * len(self.frames) // width
            end = max((i + 1) * len(self.frames) // width, start + 1)

            for j in range(start, end):
                frame = self.frames[j] if j < len(self.frames) else Rgb()
                rgb.r += frame.r * 255
                rgb.g += frame.g * 255
                rgb.b += frame.b * 255

            n = end - start

            ret.append(_uchar(rgb.r / n))
            ret.append(_uchar(rgb.g / n))
            ret.append(_uchar(rgb.b / n))

        return bytes(ret)


def reference_frames(
    samples: Sequence[float], rate: int, transform: Transform = dft
) -> MoodbarBuilder:
    """The builder as it is just before Finish."""
    builder = MoodbarBuilder(BANDS, rate)
    spectrum = FastSpectrum(rate, transform, builder.add_frame)
    spectrum.transform_ip(samples)
    return builder


def reference_moodbar(samples: Sequence[float], rate: int, transform: Transform = dft) -> bytes:
    return reference_frames(samples, rate, transform).finish(WIDTH)
