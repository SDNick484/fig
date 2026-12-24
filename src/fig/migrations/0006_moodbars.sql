-- One moodbar per track. See fig/moodbar/store.py.
CREATE TABLE moodbars (
    track_id INTEGER PRIMARY KEY REFERENCES tracks (id),
    content_key TEXT NOT NULL,      -- tracks.content_key when the build began
    data BLOB                       -- NULL until it succeeds, empty if the track is too short
);
