# The score formula is ported from Clementine, src/library/librarybackend.cpp,
# commit de961d081 (kNewScoreSql, IncrementPlayCount, and IncrementSkipCount).
#
# This file is part of Clementine.
# Copyright 2010, David Sansome <me@davidsansome.com>
#
# Clementine is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""The score of a track, from 0 to 100."""


def new_score(score: float, plays: int, skips: int, fraction: float) -> float:
    """The score after one more play or skip.

    `score`, `plays`, and `skips` are the values from before it, and a track with
    no score yet has 0. `fraction` is how much was played: 1.0 for a counted play.
    Clementine stores an integer. This is not rounded.
    """
    percent = min(max(fraction, 0.0), 1.0) * 100
    if plays <= 0:
        return (percent + score) / 2
    return (score * (plays + skips) + percent) / (plays + skips + 1)
