import pytest

from fig.stats.score import new_score


@pytest.mark.parametrize(
    ("score", "plays", "skips", "fraction", "expected"),
    [
        (0, 0, 0, 1.0, 50),
        (50, 1, 0, 1.0, 75),
        (75, 2, 0, 0.2, 170 / 3),
        (0, 0, 3, 0.1, 5),
        # With no plays yet, the skips before do not weigh in.
        (40, 0, 7, 0.0, 20),
        # With a play, they do.
        (40, 1, 3, 1.0, 52),
        (0, 0, 0, 7.0, 50),
        (50, 1, 0, -3.0, 25),
    ],
)
def test_new_score(score: float, plays: int, skips: int, fraction: float, expected: float) -> None:
    assert new_score(score, plays, skips, fraction) == pytest.approx(expected)


def test_the_score_is_not_rounded() -> None:
    assert new_score(75, 2, 0, 0.2) == pytest.approx(56.667, abs=0.001)
    assert new_score(75, 2, 0, 0.2) != round(new_score(75, 2, 0, 0.2))
