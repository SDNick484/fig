-- Cover art. The images are files under /data/covers, named by these hashes.

-- What was found for a track, and what that answer was based on.
CREATE TABLE covers (
    track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
    hash TEXT,                              -- NULL when there is no cover
    source TEXT NOT NULL DEFAULT '',        -- 'embedded', 'folder', a provider's name, or ''
    track_basis TEXT NOT NULL DEFAULT '',   -- the file, when it was looked at
    folder_basis TEXT NOT NULL DEFAULT ''   -- the folder's images then
);

-- The image chosen from a folder, shared by its tracks. The path is relative to the library root.
CREATE TABLE cover_folders (
    directory TEXT PRIMARY KEY,
    basis TEXT NOT NULL,
    hash TEXT                               -- NULL when none of its images is usable
);
