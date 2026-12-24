-- Background jobs. A finished job is deleted, so this holds only work to do and
-- jobs that failed for good. See fig/jobs/queue.py.
CREATE TABLE jobs (
    -- Never reused. The order of ids is the order the jobs were added in.
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'running', 'failed')),
    -- Unix time before which a queued job must wait. 0 is "now", whatever the clock says.
    run_at REAL NOT NULL DEFAULT 0,
    -- Failures so far.
    attempts INTEGER NOT NULL DEFAULT 0,
    -- Counts starts, so a result from an earlier run cannot end a later one.
    run INTEGER NOT NULL DEFAULT 0,
    -- 1 if the job was added again while it was running.
    again INTEGER NOT NULL DEFAULT 0,
    -- The latest failure.
    error TEXT,
    UNIQUE (kind, key)
);

CREATE INDEX jobs_next ON jobs (state, priority DESC, id);
