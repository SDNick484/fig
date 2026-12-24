-- Covers that somebody chose. The images are files under /data/chosen-covers, named by these
-- hashes. See fig/covers/chosen.py.

-- One row for each song that was in the album. The highest `choice` among an album's songs
-- counts for all of them.
CREATE TABLE chosen_covers (
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    hash TEXT NOT NULL,
    choice INTEGER NOT NULL                 -- higher is later
);
