-- The house's radio stations.

-- AUTOINCREMENT: a browser remembers the station it plays, so no id is used twice.
CREATE TABLE radio_stations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    address TEXT NOT NULL,                  -- never part of an answer
    kind TEXT NOT NULL CHECK (kind IN ('mp3', 'aac', 'other')),
    bitrate INTEGER,                        -- kbps, if the station says
    position INTEGER NOT NULL,              -- 0, 1, 2, ... among those not removed
    added_at INTEGER NOT NULL,
    removed_at INTEGER                      -- set while Undo can bring it back
);

-- A removed station does not stand in the way of adding its address again.
CREATE UNIQUE INDEX radio_stations_address ON radio_stations (address) WHERE removed_at IS NULL;
