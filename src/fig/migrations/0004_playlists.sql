-- Saved playlists, and the copy of each device's working state.

-- AUTOINCREMENT: a browser remembers which playlist it loaded, so no id is used twice.
CREATE TABLE playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles (id) ON DELETE CASCADE,
    name TEXT NOT NULL,                     -- need not be unique
    position INTEGER NOT NULL,              -- 0, 1, 2, ... within the profile
    kind TEXT NOT NULL CHECK (kind IN ('static', 'smart')),
    rules TEXT CHECK (rules IS NULL OR json_valid(rules)),
    revision INTEGER NOT NULL DEFAULT 1,    -- of the contents, not the name or position
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    CHECK ((kind = 'smart') = (rules IS NOT NULL))
);

CREATE INDEX playlists_profile ON playlists (profile_id, position);

-- A static playlist's tracks. The same track may appear more than once.
CREATE TABLE playlist_items (
    playlist_id INTEGER NOT NULL REFERENCES playlists (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    track_id INTEGER NOT NULL REFERENCES tracks (id),
    PRIMARY KEY (playlist_id, position)
) WITHOUT ROWID;

-- The profiles that have been given the default smart playlists. They are given once,
-- so a default that its owner deletes stays deleted.
CREATE TABLE smart_defaults (
    profile_id INTEGER PRIMARY KEY REFERENCES profiles (id) ON DELETE CASCADE
);

CREATE TABLE device_state (
    device_id TEXT NOT NULL,                -- the fig_device cookie
    profile_id INTEGER NOT NULL REFERENCES profiles (id) ON DELETE CASCADE,
    state TEXT NOT NULL,                    -- JSON that only the client reads
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (device_id, profile_id)
);

CREATE INDEX device_state_updated_at ON device_state (updated_at);
