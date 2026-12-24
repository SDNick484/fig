-- The lookup of covers for all albums that lack one. See fig/covers/lookup_job.py.

-- The latest one, if anybody ever started one. A new one replaces it, under a new id.
CREATE TABLE cover_lookup (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    running INTEGER NOT NULL,               -- 0 once it is finished or stopped
    total INTEGER NOT NULL,                 -- the albums on its list when it was started
    done INTEGER NOT NULL DEFAULT 0,
    found INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0     -- how often in a row there was no answer
);

-- The albums on its list that are not done.
CREATE TABLE cover_lookup_albums (
    id INTEGER PRIMARY KEY,
    lookup_id INTEGER NOT NULL REFERENCES cover_lookup (id) ON DELETE CASCADE,
    key TEXT NOT NULL,                      -- the album, as in the key of a cover job
    tries INTEGER NOT NULL DEFAULT 0,       -- how often it was begun
    UNIQUE (lookup_id, key)
);
