"""16 numbers that say what a moodbar is like, to compare one song with another."""

import numpy as np

COUNT = 16
_PERCENTILES = (10, 50, 90)


def features(data: bytes) -> bytes:
    """The features of a moodbar: 16 little-endian float32, 64 bytes.

    `data` is columns of red, green, and blue, a byte each. b"" for data that is empty
    or not a multiple of 3. Equal moodbars give equal bytes.

    A color is its byte / 255. The brightness of a column is the mean of its three
    colors. A color's share is that color / the sum of the three, and 1/3 in a black
    column. A spread is the standard deviation over the columns.

    | Index  | Value                                        | Range              |
    |--------|----------------------------------------------|--------------------|
    | 0, 1   | mean and spread of red                       | 0 to 1, 0 to 0.5   |
    | 2, 3   | mean and spread of green                     | 0 to 1, 0 to 0.5   |
    | 4, 5   | mean and spread of blue                      | 0 to 1, 0 to 0.5   |
    | 6, 7   | mean and spread of red's share               | 0 to 1, 0 to 0.5   |
    | 8, 9   | mean and spread of green's share             | 0 to 1, 0 to 0.5   |
    | 10, 11 | mean and spread of blue's share              | 0 to 1, 0 to 0.5   |
    | 12     | 10th percentile of the brightness            | 0 to 1             |
    | 13     | 50th percentile of the brightness            | 0 to 1             |
    | 14     | 90th percentile of the brightness            | 0 to 1             |
    | 15     | mean step in brightness to the next column,  | 0 to 1             |
    |        | without its sign                             |                    |

    These are the measured values, not scaled against a library. Their spreads over a
    library differ, and all are small, so a reader that takes a distance between two
    songs standardizes each of the 16 first: minus the library's mean, divided by its
    standard deviation, and 0 where that is 0.

    In the database, `moodbars.features` is NULL until it is worked out and b"" when
    there is none. It belongs to the row's content_key: one that is not the track's is
    out of date, like the moodbar.
    """
    if not data or len(data) % 3:
        return b""
    colors = np.frombuffer(data, np.uint8).reshape(-1, 3) / 255.0
    total = colors.sum(axis=1, keepdims=True)
    shares = np.divide(colors, total, out=np.full_like(colors, 1 / 3), where=total > 0)
    brightness = colors.mean(axis=1)
    step = np.abs(np.diff(brightness)).mean() if len(brightness) > 1 else 0.0
    values = [
        *(value for color in colors.T for value in (color.mean(), color.std())),
        *(value for share in shares.T for value in (share.mean(), share.std())),
        *np.percentile(brightness, _PERCENTILES),
        step,
    ]
    return np.array(values, dtype="<f4").tobytes()
