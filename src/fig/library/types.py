"""What is read from one file."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FileTags:
    """The tag and technical columns of `tracks`, by the same names.

    The columns that describe the file itself, and the compilation flags that
    depend on other files, belong to the scanner and are not here.
    """

    title: str = ""
    title_sort: str = ""
    artist: str = ""
    artist_sort: str = ""
    album: str = ""
    album_sort: str = ""
    album_artist: str = ""
    album_artist_sort: str = ""
    composer: str = ""
    composer_sort: str = ""
    genre: str = ""
    genres: str = ""
    comment: str = ""
    track_no: int | None = None
    disc_no: int | None = None
    year: int | None = None
    original_year: int | None = None
    compilation_tag: bool = False
    effective_album_artist: str = ""
    effective_original_year: int | None = None
    length_ms: int | None = None
    codec: str = ""
    container: str = ""
    bitrate: int | None = None
    sample_rate: int | None = None
    bit_depth: int | None = None
    channels: int | None = None
    has_embedded_cover: bool = False
    mb_artist_id: str = ""
    mb_album_artist_id: str = ""
    mb_release_id: str = ""
    mb_release_group_id: str = ""
    mb_recording_id: str = ""
