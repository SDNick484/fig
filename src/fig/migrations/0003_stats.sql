-- What each profile has heard, and how it rated it. Tracks are never deleted.

CREATE TABLE stats (
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    track_id INTEGER NOT NULL REFERENCES tracks(id),
    play_count INTEGER NOT NULL DEFAULT 0,
    skip_count INTEGER NOT NULL DEFAULT 0,
    score REAL,                                        -- NULL until a play or a skip
    rating INTEGER CHECK (rating BETWEEN 0 AND 10),    -- half stars
    first_played INTEGER,
    last_played INTEGER,
    PRIMARY KEY (profile_id, track_id)
) WITHOUT ROWID;

CREATE INDEX stats_last_played ON stats (profile_id, last_played);

-- Every play and skip. The browser makes event_id, so a repeat changes nothing.
CREATE TABLE plays (
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    event_id TEXT NOT NULL,
    track_id INTEGER NOT NULL REFERENCES tracks(id),
    kind TEXT NOT NULL CHECK (kind IN ('play', 'skip')),
    fraction REAL NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY (profile_id, event_id)
);
