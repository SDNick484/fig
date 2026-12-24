import pytest

from fig.lyrics.lrc import LrcLine, parse_lrc


def lines(text: str) -> list[tuple[int, str]] | None:
    parsed = parse_lrc(text)
    return None if parsed is None else [(line.ms, line.text) for line in parsed]


def test_one_line() -> None:
    assert parse_lrc("[01:02.34] Words ") == [LrcLine(62340, "Words")]


def test_several_timestamps_on_one_line() -> None:
    assert lines("[00:02.00] [00:00.00]Chorus\n[00:01.00]Verse") == [
        (0, "Chorus"),
        (1000, "Verse"),
        (2000, "Chorus"),
    ]


@pytest.mark.parametrize(("fraction", "ms"), [(".5", 500), (".05", 50), (".005", 5), (":25", 250)])
def test_fraction_digits(fraction: str, ms: int) -> None:
    assert lines(f"[00:01{fraction}]x") == [(1000 + ms, "x")]


def test_no_fraction_and_three_digit_minutes() -> None:
    assert lines("[100:00]late\n[0:7]early") == [(7000, "early"), (6_000_000, "late")]


@pytest.mark.parametrize("newline", ["\r\n", "\r", "\n"])
def test_line_breaks(newline: str) -> None:
    assert lines(f"[00:01.00]a{newline}[00:02.00]b{newline}") == [(1000, "a"), (2000, "b")]


def test_byte_order_mark_and_indent() -> None:
    assert lines("\ufeff[00:01.00]a\n  [00:02.00]b") == [(1000, "a"), (2000, "b")]


def test_metadata_tags_and_blank_lines_are_skipped() -> None:
    text = "[ar:Alex Band]\n[ti:Morning]\n[#:comment]\n\n[00:01.00]a\n[length: 2:00]"
    assert lines(text) == [(1000, "a")]


def test_positive_offset_moves_lines_earlier() -> None:
    assert lines("[offset:+500]\n[00:02.00]a") == [(1500, "a")]


def test_negative_offset_after_the_lines() -> None:
    assert lines("[00:02.00]a\n[OFFSET: -500]") == [(2500, "a")]


def test_times_before_the_start_become_zero() -> None:
    assert lines("[offset:5000]\n[00:01.00]a\n[00:02.00]b") == [(0, "a"), (0, "b")]


def test_equal_times_keep_the_order_of_the_file() -> None:
    assert lines("[00:01.00]second\n[00:00.00]first\n[00:01.00]third") == [
        (0, "first"),
        (1000, "second"),
        (1000, "third"),
    ]


def test_a_line_with_only_a_timestamp_stays_empty() -> None:
    assert lines("[00:01.00]a\n[00:02.00]\n[00:03.00]b") == [(1000, "a"), (2000, ""), (3000, "b")]


def test_word_timestamps_are_removed() -> None:
    text = "[00:12.00]<00:12.00> Morning <00:12.34> has <00:13>come\n[00:14.00]a<00:14.50>gain"
    assert lines(text) == [(12000, "Morning has come"), (14000, "again")]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "First line\nSecond line",
        "[Chorus]\nla la",
        "[ar:Alex Band]\n[ti:Morning]",
        "[00:01.00]a\nno timestamp here",
        "[00:99.00]a",
        "[offset:soon]\n[00:01.00]a",
        f"[{'9' * 5000}:00.00]a",
        f"[offset:{'9' * 5000}]\n[00:01.00]a",
    ],
    ids=["empty", "plain", "chorus", "metadata", "mixed", "seconds", "offset", "huge", "far"],
)
def test_not_usable_as_lrc(text: str) -> None:
    assert parse_lrc(text) is None


def test_expansion_is_limited() -> None:
    line = "[00:01.00]" * 200 + "x" * 6000  # 200 copies of 6000 characters
    assert parse_lrc(line) is None
    assert parse_lrc("[00:01.00]" * 100 + "x" * 6000) is not None
