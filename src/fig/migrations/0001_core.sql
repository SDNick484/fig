-- The library and the listeners. Unknown text is '', and an unknown number is NULL.

-- One row per file. A scan never deletes a row, so other tables may refer to tracks(id).
CREATE TABLE tracks (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,              -- relative to the library root
    directory TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    content_key TEXT NOT NULL DEFAULT '',
    added_at INTEGER NOT NULL,
    missing_since INTEGER,                  -- NULL while the file is there
    read_error TEXT NOT NULL DEFAULT '',

    title TEXT NOT NULL DEFAULT '',
    title_sort TEXT NOT NULL DEFAULT '',
    artist TEXT NOT NULL DEFAULT '',
    artist_sort TEXT NOT NULL DEFAULT '',
    album TEXT NOT NULL DEFAULT '',
    album_sort TEXT NOT NULL DEFAULT '',
    album_artist TEXT NOT NULL DEFAULT '',
    album_artist_sort TEXT NOT NULL DEFAULT '',
    composer TEXT NOT NULL DEFAULT '',
    composer_sort TEXT NOT NULL DEFAULT '',
    genre TEXT NOT NULL DEFAULT '',         -- the first one
    genres TEXT NOT NULL DEFAULT '',        -- all of them, joined with '; '
    comment TEXT NOT NULL DEFAULT '',
    track_no INTEGER,
    disc_no INTEGER,
    year INTEGER,
    original_year INTEGER,

    compilation_tag INTEGER NOT NULL DEFAULT 0,
    compilation_detected INTEGER NOT NULL DEFAULT 0,
    compilation_effective INTEGER NOT NULL DEFAULT 0,
    effective_album_artist TEXT NOT NULL DEFAULT '',    -- album artist, or artist
    effective_original_year INTEGER,                    -- original year, or year

    length_ms INTEGER,
    codec TEXT NOT NULL DEFAULT '',
    container TEXT NOT NULL DEFAULT '',
    bitrate INTEGER,
    sample_rate INTEGER,
    bit_depth INTEGER,
    channels INTEGER,
    has_embedded_cover INTEGER NOT NULL DEFAULT 0,

    mb_artist_id TEXT NOT NULL DEFAULT '',
    mb_album_artist_id TEXT NOT NULL DEFAULT '',
    mb_release_id TEXT NOT NULL DEFAULT '',
    mb_release_group_id TEXT NOT NULL DEFAULT '',
    mb_recording_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX tracks_directory ON tracks (directory);
CREATE INDEX tracks_content_key ON tracks (content_key);
CREATE INDEX tracks_missing_since ON tracks (missing_since);

-- What the collection is grouped by.
CREATE INDEX tracks_effective_album_artist ON tracks (effective_album_artist);
CREATE INDEX tracks_artist ON tracks (artist);
CREATE INDEX tracks_album ON tracks (album);
CREATE INDEX tracks_year ON tracks (year);
CREATE INDEX tracks_effective_original_year ON tracks (effective_original_year);
CREATE INDEX tracks_genre ON tracks (genre);
CREATE INDEX tracks_composer ON tracks (composer);

-- AUTOINCREMENT: a browser remembers its profile's id, which must not pass to a new one.
CREATE TABLE profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color TEXT NOT NULL DEFAULT '',
    email TEXT UNIQUE COLLATE NOCASE,
    settings TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(settings)),
    created_at INTEGER NOT NULL
);
