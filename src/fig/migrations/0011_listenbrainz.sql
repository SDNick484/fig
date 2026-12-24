-- The ListenBrainz account of each profile, and what was sent to which account.

CREATE TABLE listenbrainz_accounts (
    profile_id INTEGER PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
    user_name TEXT NOT NULL,
    -- A credential. No response, log line, or error message may hold it.
    token TEXT NOT NULL,
    -- Plays from this Unix time on are sent. 0 once the listener asks for the past ones too.
    since INTEGER NOT NULL,
    -- 1 after ListenBrainz refused the token. Nothing is sent until there is a new one.
    refused INTEGER NOT NULL DEFAULT 0,
    -- Tries in a row that got no useful answer, and the Unix time to wait for.
    failures INTEGER NOT NULL DEFAULT 0,
    retry_at REAL NOT NULL DEFAULT 0
);

-- Plays that an account has, or that ListenBrainz does not take. By account name, and kept
-- after disconnecting, so that nothing is sent to one account twice.
CREATE TABLE listenbrainz_sent (
    profile_id INTEGER NOT NULL,
    user_name TEXT NOT NULL,
    event_id TEXT NOT NULL,
    sent_at INTEGER,                        -- NULL for a play they do not take
    PRIMARY KEY (profile_id, user_name, event_id),
    FOREIGN KEY (profile_id, event_id) REFERENCES plays(profile_id, event_id) ON DELETE CASCADE
) WITHOUT ROWID;

-- For the last time, and for the deletion of a play, which looks here by event.
CREATE INDEX listenbrainz_sent_at ON listenbrainz_sent (profile_id, user_name, sent_at);
CREATE INDEX listenbrainz_sent_event ON listenbrainz_sent (profile_id, event_id);
