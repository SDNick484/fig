-- Library scans. The tracks themselves are in 0001_core.sql. See fig/library/scanner.py.

-- The latest finished scan, and the one that is not finished yet, if any. A scan can take
-- several jobs, and each adds to the same row.
CREATE TABLE scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    state TEXT NOT NULL CHECK (state IN ('running', 'unavailable', 'finished')),
    finished_at INTEGER,                    -- NULL until it is finished
    added INTEGER NOT NULL DEFAULT 0,
    changed INTEGER NOT NULL DEFAULT 0,
    moved INTEGER NOT NULL DEFAULT 0,
    missing INTEGER NOT NULL DEFAULT 0,
    -- Tracks that were gone, but too many at once to believe. The next scan decides.
    held INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE scan_errors (
    scan_id INTEGER NOT NULL REFERENCES scans (id) ON DELETE CASCADE,
    path TEXT NOT NULL,                     -- '' is the library itself
    message TEXT NOT NULL,
    -- 'walk': found while listing folders, which every job of a scan does again.
    -- 'read': a file that could not be opened. It is tried again by the next scan.
    -- 'note': found at the end.
    stage TEXT NOT NULL CHECK (stage IN ('walk', 'read', 'note')),
    PRIMARY KEY (scan_id, path)
);

-- New files that hold no readable audio. They are not tracks, and are not opened again
-- until their size or time changes. A track that becomes unreadable has read_error instead.
CREATE TABLE damaged_files (
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    message TEXT NOT NULL
);

-- New files whose tags are those of a track that is gone. When all files have been read,
-- each takes over that track or becomes a new one. Until then nobody can see them.
CREATE TABLE waiting_files (
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    content_key TEXT NOT NULL,
    tags TEXT NOT NULL                      -- a FileTags as JSON
);
