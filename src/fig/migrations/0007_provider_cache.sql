-- What each provider answered. Not found expires, and found does not.
CREATE TABLE provider_cache (
    provider TEXT NOT NULL,
    key TEXT NOT NULL,
    found INTEGER NOT NULL,
    payload TEXT,               -- JSON with a version, NULL for not found and for covers
    expires_at INTEGER,         -- NULL for found
    PRIMARY KEY (provider, key)
) WITHOUT ROWID;
